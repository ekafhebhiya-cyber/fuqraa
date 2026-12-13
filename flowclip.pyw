"""FlowClip Windows desktop setup."""

from concurrent.futures import ThreadPoolExecutor
import ctypes
import os
from pathlib import Path
from queue import Empty, SimpleQueue
import sys

if getattr(sys, "frozen", False):
    embedded = Path(sys._MEIPASS)
    for key, directory in (("TCL_LIBRARY", "_tcl_data"), ("TK_LIBRARY", "_tk_data")):
        if (embedded / directory).is_dir():
            os.environ[key] = str(embedded / directory)

import tkinter as tk
from tkinter import filedialog, font, messagebox, ttk

from flowclip_core import (
    OMNI, VEO, FREE_CREDITS, clip_cost, credit_estimate, discover_profiles, downloads_folder,
    missing_references, parse_prompts, read_prompt_file,
)
from flowclip_run import RunInputs, fingerprint, keep_windows_awake, prepare_run
from flowclip_job import Job, REPORTS, recovery_jobs, remember_job
from flowclip_drop import FileDropTarget
from flowclip_images import image_previews
from flowclip_live import RunControl, run_live
from flowclip_settings import TONES, play_tone, read_preferences, save_preferences


def register_preview_font():
    path = Path(__file__).with_name("flowclip-assets") / "DM-Sans.ttf"
    if path.is_file():
        register = ctypes.windll.gdi32.AddFontResourceExW
        register.argtypes = (ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_void_p)
        register.restype = ctypes.c_int
        register(str(path), 0x10, None)


register_preview_font()


PALETTES = {
    "Dark": ("#111520", "#191F2C", "#141A26", "#F3F4FC", "#B7C0D4", "#B8A9FF", "#A998FA", "#1B1630", "#83DFB3", "#F7C680", "#383F53"),
    "Light": ("#F3F5F8", "#FFFFFF", "#F7F8FB", "#18243A", "#52627B", "#5844C4", "#6250D0", "#FFFFFF", "#187553", "#825019", "#D7DCE7"),
}


class FlowClip:
    def __init__(self, root):
        self.root = root
        families = {name.casefold(): name for name in font.families(root)}
        self.font_family = next(
            (families[name] for name in ("dm sans", "dm sans 14pt", "dm sans 9pt") if name in families),
            "Segoe UI",
        )
        root.title("FlowClip")
        root.geometry("1280x720")
        root.minsize(950, 660)
        preferences = Path(os.environ["LOCALAPPDATA"]) / "FlowClip"
        self.preferences_path = preferences / "preferences.json"
        self.theme, tone = read_preferences(self.preferences_path)
        self.tone = tk.StringVar(value=tone)
        self.sound_test = None
        self.model = tk.StringVar(value=OMNI)
        self.ratio = tk.StringVar(value="16:9")
        self.resolution = tk.StringVar(value="360p")
        self.duration = tk.IntVar(value=10)
        self.search = tk.StringVar()
        self.filter = tk.StringVar(value="All")
        self.folder = downloads_folder()
        self.selected = set()
        self.path = None
        self.prompts_hash = None
        self.prompts = []
        self.empty_sections = 0
        self.file_message = ""
        self.loading = False
        self.images = {}
        self.image_hashes = {}
        self.reference_previews = {}
        self.job_active = False
        self.recovery_index = preferences / "jobs.json"
        self.pool = ThreadPoolExecutor(max_workers=2)
        self.selection_revision = 0
        self.profile_error = ""
        try:
            self.profiles = discover_profiles()
        except (OSError, ValueError, KeyError) as error:
            self.profiles = []
            self.profile_error = str(error)
        self.render()
        for variable in (self.search, self.filter):
            variable.trace_add("write", lambda *_: self.render_profiles())
        for variable in (self.model, self.resolution, self.duration):
            variable.trace_add("write", lambda *_: self.update_estimate())
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.after_idle(self.show_interrupted_jobs)
        root.after_idle(self.register_drop_target)

    def register_drop_target(self):
        try:
            self.file_drop = FileDropTarget(self.root, self.receive_dropped_files)
        except OSError:
            self.file_drop = None

    def receive_dropped_files(self, files):
        if self.job_active:
            return
        documents, images, unsupported = [], [], []
        for filename in files:
            suffix = Path(filename).suffix.lower()
            if suffix in {".txt", ".md", ".docx"}:
                documents.append(filename)
            elif suffix in {".png", ".jpg", ".jpeg"}:
                images.append(filename)
            else:
                unsupported.append(Path(filename).name)
        if len(documents) == 1:
            self.open_prompts(documents[0])
        elif documents:
            messagebox.showwarning("Prompts file", "Drop one prompts file at a time.", parent=self.root)
        if images:
            self.add_images(images)
        if unsupported:
            messagebox.showwarning("Unsupported files", "\n".join(unsupported), parent=self.root)

    def close(self):
        self.pool.shutdown(wait=False, cancel_futures=True)
        self.root.destroy()

    def label(self, parent, text="", size=11, *, fg=None, bg=None, bold=False, **options):
        return tk.Label(
            parent, text=text, font=(self.font_family, size, "bold" if bold else "normal"),
            bg=bg or parent.cget("bg"), fg=fg or self.fg, **options,
        )

    def button(self, parent, text, command, primary=False):
        return tk.Button(
            parent, text=text, command=command, font=(self.font_family, 10, "bold"),
            bg=self.primary if primary else self.field, fg=self.on_primary if primary else self.accent,
            activebackground=self.accent, activeforeground=self.on_primary,
            highlightbackground=self.border, highlightcolor=self.accent, highlightthickness=1,
            padx=11, pady=5, relief="flat", cursor="hand2",
        )

    def frame(self, parent, bg=None, **options):
        return tk.Frame(parent, bg=bg or parent.cget("bg"), **options)

    def panel(self, parent):
        return self.frame(parent, self.card, padx=15, pady=13, highlightthickness=1,
                          highlightbackground=self.border)

    def heading(self, parent, title, subtitle, *, icon=None, icon_color=None, action=None):
        row = self.frame(parent)
        row.pack(fill="x", pady=(0, 12))
        if icon:
            badge = self.label(row, icon, 15, fg=icon_color, bg=self.field, width=3, height=2)
            badge.pack(side="left", padx=(0, 9))
        if action:
            self.bulk = self.button(row, *action)
            self.bulk.pack(side="right", padx=(5, 0))
        text = self.frame(row)
        text.pack(side="left", fill="both", expand=True)
        self.label(text, title, 13, bold=True, anchor="w").pack(fill="x")
        self.label(text, subtitle, 9, fg=self.muted, anchor="w").pack(fill="x", pady=(1, 0))

    def render(self):
        for child in self.root.winfo_children():
            child.destroy()
        (self.bg, self.card, self.field, self.fg, self.muted, self.accent,
         self.primary, self.on_primary, self.success, self.warning, self.border) = PALETTES[self.theme]
        self.root.configure(bg=self.bg)
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure("Flowclip.Horizontal.TProgressbar", troughcolor=self.field,
                        background=self.accent, bordercolor=self.field)
        style.configure("Flowclip.TCombobox", fieldbackground=self.field, background=self.field,
                        foreground=self.fg, arrowcolor=self.muted, bordercolor=self.border,
                        lightcolor=self.border, darkcolor=self.border, padding=(8, 5))
        style.map("Flowclip.TCombobox", fieldbackground=[("readonly", self.field)],
                  selectbackground=[("readonly", self.field)], selectforeground=[("readonly", self.fg)])
        self.root.option_add("*TCombobox*Listbox.background", self.card)
        self.root.option_add("*TCombobox*Listbox.foreground", self.fg)
        self.root.option_add("*TCombobox*Listbox.selectBackground", self.primary)
        self.root.option_add("*TCombobox*Listbox.selectForeground", self.on_primary)

        header = self.panel(self.root)
        header.pack(fill="x")
        self.settings_button = self.button(header, "⚙  Settings", self.settings)
        self.settings_button.pack(side="right")
        brand = self.frame(header)
        brand.pack(side="left")
        self.label(brand, "▶", 17, fg=self.on_primary, bg=self.primary, padx=8).pack(side="left", padx=(0, 8))
        text = self.frame(brand)
        text.pack(side="left")
        brand_name = self.frame(text)
        brand_name.pack(anchor="w")
        self.label(brand_name, "Flow", 17, bold=True, padx=0).pack(side="left")
        self.label(brand_name, "Clip", 17, bold=True, fg=self.accent, padx=0).pack(side="left")
        self.label(text, "Production assistant", 9, fg=self.muted, anchor="w").pack(fill="x")
        steps = self.frame(header)
        steps.place(relx=.5, rely=.5, anchor="center")
        for index, (icon, name) in enumerate((("☷", "Setup"), ("∿", "Run"), ("☑", "Summary"))):
            if index:
                self.label(steps, "──", 9, fg=self.border).pack(side="left", padx=3)
            self.label(steps, f"{icon}  {name}", 10, fg=self.accent if index == 0 else self.muted,
                       bold=index == 0).pack(side="left")

        work = self.frame(self.root, padx=20, pady=14)
        work.pack(fill="both", expand=True)
        intro = self.frame(work)
        intro.pack(fill="x", pady=(0, 12))
        self.start = self.button(intro, "▶  Start Run", self.start_run, primary=True)
        self.start.pack(side="right", ipadx=12, ipady=4)
        self.label(intro, "New run", 22, bold=True, anchor="w").pack(fill="x")
        self.label(intro, "Select your Chrome profiles, add prompts and choose video settings.",
                   fg=self.muted, anchor="w").pack(fill="x")

        viewport = self.frame(work)
        viewport.pack(fill="both", expand=True)
        scroller = ttk.Scrollbar(viewport, orient="vertical")
        body = tk.Canvas(viewport, bg=self.bg, highlightthickness=0, borderwidth=0,
                         yscrollcommand=scroller.set, yscrollincrement=16)
        body.pack(side="left", fill="both", expand=True)
        scroller.configure(command=body.yview)
        content = self.frame(body)
        window_item = body.create_window(0, 0, window=content, anchor="nw")

        def reflow(_=None):
            viewport_height = body.winfo_height()
            content_height = max(viewport_height, content.winfo_reqheight())
            body.itemconfigure(window_item, width=body.winfo_width(), height=content_height)
            body.configure(scrollregion=(0, 0, body.winfo_width(), content_height))
            if viewport_height > 1 and content_height > viewport_height:
                if not scroller.winfo_ismapped():
                    scroller.pack(side="right", fill="y", before=body)
            elif scroller.winfo_manager():
                scroller.pack_forget()
                body.yview_moveto(0)

        body.bind("<Configure>", reflow)
        content.bind("<Configure>", reflow)

        columns = self.frame(content)
        columns.pack(fill="both", expand=True)
        columns.grid_rowconfigure(0, weight=1)
        for index, (weight, width) in enumerate(((103, 255), (120, 300), (94, 235))):
            columns.grid_columnconfigure(index, weight=weight, minsize=width, uniform="setup")
        profiles, prompts, settings = [self.panel(columns) for _ in range(3)]
        for index, card in enumerate((profiles, prompts, settings)):
            card.grid(row=0, column=index, sticky="nsew", padx=(0, 14 if index < 2 else 0))
        self.build_profiles(profiles)
        self.build_prompts(prompts)
        self.build_video_settings(settings)
        self.build_calculator(content)
        save = self.panel(content)
        save.pack(fill="x", pady=(10, 0))
        self.button(save, "Browse", self.browse).pack(side="right")
        self.label(save, "Save folder", bold=True).pack(side="left", padx=(0, 12))
        self.folder_text = self.label(save, str(self.folder), fg=self.muted, anchor="w")
        self.folder_text.pack(fill="x")
        self.label(save, "New job folder · 001.mp4, 002.mp4, …", 9, fg=self.muted, anchor="w").pack(fill="x")
        footer = self.frame(content)
        footer.pack(fill="x", pady=(6, 0))
        self.readiness = self.label(footer, fg=self.muted)
        self.readiness.pack(side="left")
        self.label(footer, "Credits are calculated estimates.", 9, fg=self.muted).pack(side="right")
        self.render_profiles()
        self.update_file_status()

    def build_profiles(self, card):
        detail = f"{len(self.profiles)} profiles found" if not self.profile_error else "Chrome profiles could not be read"
        self.heading(card, "Chrome profiles", detail, icon="♙", icon_color=self.accent,
                     action=("Select all", self.toggle_all))
        if len(self.profiles) > 8:
            filters = self.frame(card)
            filters.pack(fill="x", pady=(0, 5))
            ttk.Combobox(filters, style="Flowclip.TCombobox", textvariable=self.filter,
                         values=("All", "Selected", "Unselected"),
                         state="readonly", width=10).pack(side="right")
            self.label(filters, "Search").pack(side="left")
            ttk.Entry(filters, textvariable=self.search, width=12).pack(side="left", fill="x", expand=True)
        self.selection_text = self.label(card, bg=self.field, pady=6)
        self.selection_text.pack(fill="x")
        listing = self.frame(card)
        listing.pack(fill="both", expand=True, pady=5)
        self.canvas = tk.Canvas(listing, bg=self.card, highlightthickness=0, height=100)
        bar = ttk.Scrollbar(listing, orient="vertical", command=self.canvas.yview)
        bar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.canvas.configure(yscrollcommand=bar.set)
        self.rows = self.frame(self.canvas)
        item = self.canvas.create_window((0, 0), window=self.rows, anchor="nw")
        self.canvas.bind("<Configure>", lambda event: self.canvas.itemconfigure(item, width=event.width))
        self.rows.bind("<Configure>", lambda _: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.refresh = self.label(card, "◷  Refresh time unknown", 9, fg=self.muted, anchor="w")
        self.refresh.pack(fill="x")

    def render_profiles(self):
        position = self.canvas.yview()[0]
        for row in self.rows.winfo_children():
            row.destroy()
        query = self.search.get().casefold()
        filter_choice = self.filter.get()
        matching = 0
        for profile in self.profiles:
            checked = profile.directory in self.selected
            if query not in profile.name.casefold() or (filter_choice == "Selected" and not checked) or (
                filter_choice == "Unselected" and checked
            ):
                continue
            matching += 1
            row = self.frame(self.rows, pady=5)
            row.pack(fill="x")
            value = tk.BooleanVar(value=checked)
            check = tk.Checkbutton(
                row, text=f"{profile.name[:1].upper()}   {profile.name}", variable=value,
                command=lambda directory=profile.directory: self.toggle_profile(directory),
                bg=self.card, fg=self.fg, selectcolor=self.field, activebackground=self.card,
                activeforeground=self.fg, font=(self.font_family, 10, "bold"),
            )
            check.value = value
            check.profile_directory = profile.directory
            self.label(row, "50 credits", 9, fg=self.success).pack(side="right")
            check.pack(side="left")
        if not matching:
            detail = self.profile_error or ("No profiles match your filters." if self.profiles else "No Chrome profiles found.")
            self.label(self.rows, detail, 9, fg=self.muted, wraplength=220).pack(anchor="w", pady=8)
        self.refresh.configure(text=f"{matching} matching  ·  ◷ Refresh time unknown" if len(self.profiles) > 8 else "◷  Refresh time unknown")
        count = len(self.selected)
        self.selection_text.configure(text=f"{count} selected   │   {count * FREE_CREDITS} est. credits")
        self.bulk.configure(text="Unselect all" if count and count == len(self.profiles) else "Select all")
        self.rows.update_idletasks()
        self.canvas.yview_moveto(position)
        self.update_estimate()

    def toggle_profile(self, directory):
        focus = self.root.focus_get()
        self.selected.symmetric_difference_update({directory})
        self.render_profiles()
        if getattr(focus, "profile_directory", None) == directory:
            for row in self.rows.winfo_children():
                for control in row.winfo_children():
                    if getattr(control, "profile_directory", None) == directory:
                        control.focus_set()
                        return
            self.bulk.focus_set()

    def toggle_all(self):
        directories = {profile.directory for profile in self.profiles}
        self.selected = set() if self.selected == directories else directories
        self.render_profiles()

    def build_prompts(self, card):
        self.heading(card, "Prompts & references", "Upload prompts and optional images",
                     icon="▤", icon_color="#85BAE7" if self.theme == "Dark" else "#266699")
        actions = self.frame(card)
        actions.pack(fill="x")
        self.label(actions, "Prompts file", bold=True).pack(side="left")
        self.remove_file = self.button(actions, "Remove ×", self.clear_prompts)
        self.remove_file.pack(side="right")
        self.file_button = self.button(card, "Choose file", self.choose_prompts)
        self.file_button.pack(fill="x", pady=6, ipady=6)
        self.file_status = self.label(card, "", 9, fg=self.muted, wraplength=290, justify="left", anchor="w")
        self.file_status.pack(fill="x")
        refs = self.frame(card, pady=7)
        refs.pack(fill="x")
        self.image_count = self.label(refs, "Reference images", bold=True)
        self.image_count.pack(side="left")
        self.button(refs, "Add images", self.choose_images).pack(side="right")
        self.image_canvas = tk.Canvas(card, height=91, bg=self.card, highlightthickness=0)
        self.image_canvas.pack(fill="x")
        image_scroll = ttk.Scrollbar(card, orient="horizontal", command=self.image_canvas.xview)
        image_scroll.pack(fill="x", pady=(1, 4))
        self.image_canvas.configure(xscrollcommand=image_scroll.set)
        self.image_tray = self.frame(self.image_canvas)
        self.image_canvas.create_window(0, 0, window=self.image_tray, anchor="nw")
        self.image_tray.bind("<Configure>", lambda _: self.image_canvas.configure(
            scrollregion=self.image_canvas.bbox("all")))
        self.visible_image_keys = None
        self.reference_status = self.label(card, "", 9, fg=self.muted, wraplength=300, justify="left", anchor="w")
        self.reference_status.pack(fill="x")
        self.update_images()

    def choose_prompts(self):
        filename = filedialog.askopenfilename(parent=self.root, filetypes=[
            ("Prompt files", "*.txt *.md *.docx"), ("All files", "*.*"),
        ])
        if not filename:
            return
        self.open_prompts(filename)

    def open_prompts(self, filename):
        self.clear_prompts()
        self.path = Path(filename)
        self.loading = True
        self.update_file_status()
        revision = self.selection_revision
        future = self.pool.submit(self.load_prompts, self.path)
        self.root.after(40, self.receive_prompts, future, revision)

    @staticmethod
    def load_prompts(path):
        digest = fingerprint(path)
        prompts, empty_sections = parse_prompts(read_prompt_file(path))
        if fingerprint(path) != digest:
            raise ValueError("The file changed while it was being read. Choose it again.")
        return prompts, empty_sections, digest

    def receive_prompts(self, future, revision):
        if revision != self.selection_revision:
            return
        if not future.done():
            self.root.after(40, self.receive_prompts, future, revision)
            return
        self.loading = False
        try:
            self.prompts, self.empty_sections, self.prompts_hash = future.result()
        except Exception as error:
            self.file_message = f"{self.path.name}: {error}"
        self.update_file_status()

    def clear_prompts(self):
        self.selection_revision += 1
        self.path = None
        self.prompts_hash = None
        self.prompts = []
        self.empty_sections = 0
        self.file_message = ""
        self.loading = False
        self.update_file_status()

    def update_file_status(self):
        text = "Choose file" if not self.path else f"{self.path.name}   ·   Change file"
        self.file_button.configure(text=text)
        self.remove_file.configure(state="normal" if self.path else "disabled")
        detail = self.file_message or "End every prompt with %%%."
        if self.loading:
            detail = "Reading the file…"
        elif self.prompts:
            detail = f"{len(self.prompts)} prompts found"
            if self.empty_sections:
                detail += f" · {self.empty_sections} empty sections"
        self.file_status.configure(text=detail, fg=self.warning if self.file_message else self.muted)
        self.update_images()
        self.update_estimate()

    def choose_images(self):
        paths = filedialog.askopenfilenames(parent=self.root, filetypes=[("Images", "*.png *.jpg *.jpeg")])
        self.add_images(paths)

    def add_images(self, paths):
        errors = []
        for filename in paths:
            path = Path(filename)
            key = path.stem.casefold()
            if path.suffix.lower() not in {".jpg", ".jpeg", ".png"} or not all(
                character.isalnum() or character in "_-" for character in path.stem
            ):
                errors.append(f"{path.name}: use PNG/JPG/JPEG and a stem with letters, digits, underscores or hyphens.")
                continue
            if key in self.images:
                errors.append(f"{path.name}: duplicate reference name.")
                continue
            try:
                with path.open("rb") as stream:
                    signature = stream.read(8)
                expected = b"\x89PNG\r\n\x1a\n" if path.suffix.lower() == ".png" else b"\xff\xd8\xff"
                if not signature.startswith(expected):
                    raise ValueError("Image header does not match the file extension.")
                digest = fingerprint(path)
                previews = image_previews(path)
            except (OSError, ValueError) as error:
                errors.append(f"{path.name}: {error}")
                continue
            self.images[key] = path
            self.image_hashes[key] = digest
            self.reference_previews[key] = previews
        self.update_images()
        if errors:
            messagebox.showwarning("Reference images", "\n".join(errors), parent=self.root)

    def remove_image(self, key):
        self.images.pop(key, None)
        self.image_hashes.pop(key, None)
        self.reference_previews.pop(key, None)
        self.update_images()

    def preview_image(self, key):
        window = tk.Toplevel(self.root, bg=self.card, padx=16, pady=14)
        window.title(f"@{self.images[key].stem}")
        window.transient(self.root)
        photo = tk.PhotoImage(master=window, data=self.reference_previews[key][1])
        preview = self.label(window, image=photo)
        preview.image = photo
        preview.pack()
        self.button(window, "Close", window.destroy).pack(anchor="e", pady=(8, 0))
        window.bind("<Escape>", lambda _: window.destroy())

    def update_images(self):
        keys = tuple(self.images)
        if self.visible_image_keys != keys:
            self.visible_image_keys = keys
            for tile in self.image_tray.winfo_children():
                tile.destroy()
            for key in keys:
                path = self.images[key]
                tile = self.frame(self.image_tray)
                tile.pack(side="left", padx=(0, 8))
                photo = tk.PhotoImage(master=tile, data=self.reference_previews[key][0])
                thumbnail = self.button(tile, "", lambda name=key: self.preview_image(name))
                thumbnail.configure(image=photo, padx=0, pady=0, takefocus=True)
                thumbnail.image = photo
                thumbnail.pack()
                thumbnail.bind("<Delete>", lambda _, name=key: self.remove_image(name))
                remove = self.button(tile, "×", lambda name=key: self.remove_image(name))
                remove.configure(padx=1, pady=0)
                remove.place(relx=1, x=-2, y=2, anchor="ne")
                tag = "@" + path.stem
                self.label(tile, tag if len(tag) <= 10 else tag[:9] + "…", 9, fg=self.muted).pack()
            add = self.button(self.image_tray, "+", self.choose_images)
            add.configure(width=5, height=2)
            add.pack(side="left", anchor="n")
        self.image_count.configure(text=f"Reference images  ·  {len(self.images)}")
        missing = missing_references(self.prompts, self.images)
        detail = "Images attach automatically when their @name appears in a prompt."
        if missing:
            count = len({number for shots in missing.values() for number in shots})
            names = " · ".join(f"@{name} ({', '.join(map(str, shots))})" for name, shots in missing.items())
            detail = f"Missing references in {count} prompts. {names}"
        self.reference_status.configure(text=detail, fg=self.warning if missing else self.muted)

    def segments(self, parent, variable, options):
        group = self.frame(parent)
        group.pack(fill="x", pady=(3, 9))
        controls = []
        for option in options:
            control = tk.Radiobutton(
                group, text=option, variable=variable, value=option, indicatoron=False,
                bg=self.field, fg=self.fg, activebackground=self.card, activeforeground=self.fg,
                selectcolor=self.primary, relief="flat", font=(self.font_family, 10, "bold"), pady=4,
            )
            control.pack(side="left", fill="x", expand=True, padx=(0, 3))
            controls.append(control)
        return controls

    def build_video_settings(self, card):
        self.heading(card, "Video settings", "Choose model and quality", icon="☷", icon_color=self.success)
        self.label(card, "Model", bold=True).pack(anchor="w")
        ttk.Combobox(card, style="Flowclip.TCombobox", textvariable=self.model, values=(OMNI, VEO),
                     state="readonly").pack(fill="x", pady=(4, 10))
        self.label(card, "Aspect ratio", bold=True).pack(anchor="w")
        self.segments(card, self.ratio, ("16:9", "9:16"))
        self.resolution_label = self.label(card, "Resolution", bold=True)
        self.resolution_label.pack(anchor="w")
        self.resolution_buttons = self.segments(card, self.resolution, ("360p", "720p"))
        self.duration_label = self.label(card, "Duration", bold=True)
        self.duration_label.pack(anchor="w")
        self.slider = tk.Scale(card, from_=3, to=10, orient="horizontal", variable=self.duration,
                               showvalue=False, bg=self.card, fg=self.fg, troughcolor=self.field,
                               highlightthickness=0, activebackground=self.accent)
        self.slider.pack(fill="x")
        self.label(card, "3s                                      10s", 9, fg=self.muted).pack(fill="x")
        self.label(card, "✓  One clip per prompt", fg=self.success).pack(anchor="w", pady=(9, 0))

    def build_calculator(self, parent):
        card = self.panel(parent)
        card.pack(fill="x", pady=(10, 0))
        for index in range(3):
            card.columnconfigure(index, weight=1, uniform="estimate")
        capacity, costs, note = [self.frame(card) for _ in range(3)]
        for index, block in enumerate((capacity, costs, note)):
            block.grid(row=0, column=index, sticky="nsew", padx=(0, 12))
        self.label(capacity, "Credit calculator  ·  Estimates", bold=True).pack(anchor="w")
        self.capacity = self.label(capacity, "", 20, bold=True)
        self.capacity.pack(anchor="w")
        self.progress = ttk.Progressbar(capacity, style="Flowclip.Horizontal.TProgressbar")
        self.progress.pack(fill="x")
        self.percent = self.label(capacity, "", 9, fg=self.muted)
        self.percent.pack(anchor="w")
        self.cost_values = {}
        for label in ("Available credits", "Cost per clip", "Extra credits needed"):
            row = self.frame(costs)
            row.pack(fill="x", pady=2)
            self.label(row, label, fg=self.muted).pack(side="left")
            value = self.label(row, "", bold=True)
            value.pack(side="right")
            self.cost_values[label] = value
        self.note = self.label(note, "", 10, wraplength=260, justify="left", anchor="w")
        self.note.pack(fill="both", expand=True)

    def update_estimate(self):
        fixed = self.model.get() == VEO
        state = "disabled" if fixed else "normal"
        self.resolution_label.configure(text="Resolution · 720p Fixed" if fixed else "Resolution")
        for button in self.resolution_buttons:
            button.configure(state=state)
        self.slider.configure(state=state)
        self.duration_label.configure(text="Duration · 8 sec Fixed" if fixed else f"Duration · {self.duration.get()} sec")
        cost = clip_cost(self.model.get(), self.resolution.get(), self.duration.get())
        estimate = credit_estimate([FREE_CREDITS] * len(self.selected), cost, len(self.prompts))
        self.capacity.configure(text=f"{estimate.covered} / {len(self.prompts)}" if self.prompts else "—")
        self.progress.configure(value=estimate.percent)
        self.percent.configure(text=f"{estimate.percent}% of prompts   ·   {estimate.remaining} remaining" if self.prompts else "Clips possible")
        for label, value in zip(self.cost_values, (estimate.available, cost, estimate.extra)):
            self.cost_values[label].configure(text=str(value))
        if not self.prompts:
            note, color = "Add a valid prompts file for an estimate.", self.muted
        elif estimate.remaining:
            note = f"{estimate.remaining} prompts will remain. Add about {estimate.profiles} free profiles. You can start with a selected profile."
            color = self.warning
        else:
            note, color = "Enough estimated credits", self.success
        self.note.configure(text=note, fg=color)
        blocker = ""
        if self.loading:
            blocker = "Reading the file…"
        elif not self.prompts:
            blocker = "Choose a valid prompts file"
        elif not self.selected:
            blocker = "Select at least one free Chrome profile"
        self.start.configure(state="disabled" if blocker or self.job_active else "normal")
        self.readiness.configure(text=f"●  {blocker or 'Setup ready'}", fg=self.muted if blocker else self.success)

    def browse(self):
        selected = filedialog.askdirectory(parent=self.root, initialdir=self.folder, mustexist=True)
        if selected:
            self.folder = Path(selected)
            self.folder_text.configure(text=str(self.folder))

    def settings(self):
        window = tk.Toplevel(self.root, bg=self.card, padx=20, pady=18)
        window.title("Settings")
        window.transient(self.root)
        window.grab_set()
        self.heading(window, "Settings", "Appearance")
        for theme in PALETTES:
            self.button(window, theme, lambda name=theme: self.change_theme(window, name),
                        primary=theme == self.theme).pack(fill="x", pady=3)
        self.label(window, "Alarm sound", bold=True).pack(anchor="w", pady=(10, 3))
        tone = ttk.Combobox(window, style="Flowclip.TCombobox", state="readonly",
                            textvariable=self.tone, values=tuple(TONES))
        tone.pack(fill="x")
        tone.bind("<<ComboboxSelected>>", lambda _: self.persist_preferences(window))
        self.button(window, "Test sound", lambda: self.test_sound(window)).pack(fill="x", pady=4)
        self.button(window, "User guide", lambda: self.show_guide(window)).pack(fill="x", pady=4)
        self.button(window, "Done", window.destroy).pack(anchor="e", pady=(8, 0))
        window.bind("<Escape>", lambda _: window.destroy())

    def change_theme(self, window, theme):
        window.destroy()
        self.theme = theme
        self.render()
        self.settings()
        self.persist_preferences(self.root)

    def persist_preferences(self, parent):
        try:
            save_preferences(self.preferences_path, self.theme, self.tone.get())
        except OSError as error:
            messagebox.showwarning("FlowClip · Settings", str(error), parent=parent)

    def test_sound(self, parent):
        if self.sound_test is not None and not self.sound_test.done():
            return
        self.sound_test = self.pool.submit(play_tone, self.tone.get())
        self.root.after(50, self.check_sound, parent)

    def check_sound(self, parent):
        if not self.sound_test.done():
            self.root.after(50, self.check_sound, parent)
            return
        try:
            self.sound_test.result()
        except RuntimeError as error:
            if parent.winfo_exists():
                messagebox.showwarning("FlowClip · Sound", str(error), parent=parent)

    def show_guide(self, settings):
        settings.destroy()
        guide = tk.Toplevel(self.root, bg=self.card, padx=20, pady=18)
        guide.title("FlowClip · User guide")
        guide.transient(self.root)
        guide.grab_set()
        self.heading(guide, "User guide", "Set up a run")
        instructions = (
            "Choose existing Chrome profiles you know are free. Sign in to Google in Chrome.\n\n"
            "Choose a TXT, MD or DOCX file. End each prompt with %%%, including the last one.\n\n"
            "A quiet village at sunrise.\n%%%\n@Ali walks across a bridge.\nKeep the camera at eye level.\n%%%\n\n"
            "Add Ali.png for the second shot. Use matching @names for other optional images.\n\n"
            "Choose model, ratio, resolution and duration. Check the estimated credits and save folder. "
            "FlowClip keeps original numbers even when a shot fails.\n\n"
            "Use Stop to end a run and open its prompt reports from Summary. Review the original project "
            "and shot before rerunning anything that needs attention."
        )
        self.label(guide, instructions, wraplength=430, justify="left", anchor="w").pack(fill="x")
        actions = self.frame(guide)
        actions.pack(fill="x", pady=(14, 0))
        self.button(actions, "Back to settings", lambda: (guide.destroy(), self.settings())).pack(side="left")
        self.button(actions, "Done", guide.destroy).pack(side="right")

    def start_run(self):
        if self.job_active or self.loading or not self.prompts or not self.selected:
            return
        fixed = self.model.get() == VEO
        inputs = RunInputs(
            prompts_file=self.path.resolve(), prompts_hash=self.prompts_hash,
            prompts=tuple(self.prompts),
            images=tuple((key, path.resolve(), self.image_hashes[key]) for key, path in self.images.items()),
            profiles=tuple(profile for profile in self.profiles if profile.directory in self.selected),
            destination=self.folder,
            model=self.model.get(), ratio=self.ratio.get(),
            resolution="720p" if fixed else self.resolution.get(),
            duration=8 if fixed else self.duration.get(),
        )
        self.job_active = True
        self.settings_button.configure(state="disabled")
        control = RunControl()
        self.update_estimate()
        run = tk.Toplevel(self.root, bg=self.card, padx=18, pady=16)
        run.title("FlowClip · Run")
        run.geometry("370x230")
        run.attributes("-topmost", True)
        run.transient(self.root)
        self.label(run, "FlowClip", 17, bold=True, anchor="w").pack(fill="x")
        activity = self.label(run, "Preparing Chrome and checking run inputs…",
                              fg=self.muted, wraplength=315, justify="left", anchor="w")
        activity.pack(fill="x", pady=14)
        self.label(run, "F8 Pause / Continue   ·   F10 Stop now", 9, fg=self.muted).pack(side="bottom", pady=(8, 0))
        actions = self.frame(run)
        actions.pack(side="bottom", fill="x")
        pause = self.button(actions, "Pause", lambda: None)
        pause.pack(side="left", fill="x", expand=True, padx=(0, 4))
        stop = self.button(actions, "Stop", lambda: None)
        stop.pack(side="right", fill="x", expand=True, padx=(4, 0))
        stop.configure(fg=("#F3A4AB" if self.theme == "Dark" else "#AD3148"))
        updates = SimpleQueue()
        future = self.pool.submit(self.prepare_flow, inputs, updates.put, control)
        confirming_stop = False

        def toggle_pause():
            if not confirming_stop and not future.done() and not control.stopping.is_set():
                paused = control.pause()
                pause.configure(text="Continue" if paused else "Pause")
                activity.configure(text="Paused" if paused else "Rechecking Flow before continuing…")

        def stop_now():
            if not future.done():
                control.stop(immediate=True)
                pause.configure(state="disabled")
                activity.configure(text="Stopping…")

        def request_stop():
            nonlocal confirming_stop
            if confirming_stop or future.done() or control.stopping.is_set():
                return
            was_paused = not control.ready.is_set()
            if not was_paused:
                control.pause()
            confirming_stop = True
            try:
                answer = messagebox.askyesnocancel(
                    "Stop this run?",
                    "Choose Yes to finish work already accepted by Flow. Choose No to stop now.",
                    parent=run,
                )
            finally:
                confirming_stop = False
            if control.emergency.is_set() or future.done():
                return
            if answer is None:
                if not was_paused:
                    control.pause()
                return
            control.stop(immediate=not answer)
            pause.configure(state="disabled")
            activity.configure(text="Finishing accepted work…" if answer else "Stopping…")

        pause.configure(command=toggle_pause)
        stop.configure(command=request_stop)
        run.protocol("WM_DELETE_WINDOW", request_stop)
        self.root.protocol("WM_DELETE_WINDOW", request_stop)
        self.poll_run_keys(future, toggle_pause, stop_now, set())
        self.root.after(40, self.receive_run, future, updates, run, activity, stop, pause, control)

    def poll_run_keys(self, future, toggle_pause, stop_now, pressed):
        if future.done():
            return
        down = {key for key in (0x77, 0x79) if ctypes.windll.user32.GetAsyncKeyState(key) & 0x8000}
        fresh = down - pressed
        if 0x79 in fresh:
            stop_now()
        elif 0x77 in fresh:
            toggle_pause()
        self.root.after(45, self.poll_run_keys, future, toggle_pause, stop_now, down)

    def prepare_flow(self, inputs, progress, control):
        with keep_windows_awake():
            chrome, folder, record = prepare_run(inputs)
            remember_job(self.recovery_index, folder)
            detail = run_live(chrome, folder, record, inputs.profiles, progress, control)
        return folder, record, detail

    def receive_run(self, future, updates, run, activity, stop, pause, control):
        try:
            while True:
                detail = updates.get_nowait()
                if control.ready.is_set() and not control.emergency.is_set():
                    activity.configure(text=detail, fg=self.muted)
        except Empty:
            pass
        if not future.done():
            self.root.after(80, self.receive_run, future, updates, run, activity, stop, pause, control)
            return
        folder = record = None
        try:
            folder, record, detail = future.result()
        except (OSError, ValueError) as error:
            detail = str(error)
        finished = record and record["stage"] in {"complete", "credits_exhausted", "stopped"}
        activity.configure(text=detail, fg=self.success if finished else self.warning)
        close = lambda: self.close_run(run, folder, record)
        pause.configure(state="disabled")
        stop.configure(text="See summary" if finished else "Stop", command=close, state="normal")
        run.protocol("WM_DELETE_WINDOW", close)

    def close_run(self, run, folder, record):
        job = None
        if record is not None:
            try:
                job = Job(folder, record)
                if record["stage"] not in {"complete", "credits_exhausted", "stopped"}:
                    job.finish("stopped")
            except (OSError, ValueError) as error:
                messagebox.showerror("FlowClip", str(error), parent=run)
                return
        run.destroy()
        self.job_active = False
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.settings_button.configure(state="normal")
        self.update_estimate()
        if job:
            self.show_summary(job)

    def open_local(self, path, parent):
        try:
            os.startfile(path)
        except OSError as error:
            messagebox.showerror("FlowClip", str(error), parent=parent)

    def show_summary(self, job):
        summary = tk.Toplevel(self.root, bg=self.bg, padx=25, pady=22)
        summary.title("FlowClip · Run summary")
        summary.geometry("820x460")
        summary.transient(self.root)
        summary.grab_set()
        counts = job.counts()
        total = sum(counts.values())
        percent = (200 * counts["Done"] + total) // (2 * total) if total else 0
        stage = job.record["stage"]
        outcomes = {"complete": "Run complete", "credits_exhausted": "Credits exhausted", "stopped": "Stopped"}
        self.label(summary, "RUN SUMMARY", 10, fg=self.accent, bold=True).pack()
        self.label(summary, outcomes.get(stage, "Needs attention"), 24, bold=True).pack(pady=(2, 14))
        columns = self.frame(summary)
        columns.pack(fill="both", expand=True)
        for index in range(2):
            columns.columnconfigure(index, weight=1, uniform="summary")
        columns.rowconfigure(0, weight=1)
        results, details = self.panel(columns), self.panel(columns)
        results.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        details.grid(row=0, column=1, sticky="nsew", padx=(8, 0))
        self.heading(results, "Results", "Clips downloaded")
        self.label(results, f"{counts['Done']} / {total}", 32, bold=True).pack(anchor="w")
        ttk.Progressbar(results, style="Flowclip.Horizontal.TProgressbar", value=percent).pack(fill="x")
        self.label(results, f"{percent}% of original prompts", 9, fg=self.muted).pack(anchor="w")
        for state, title in (("failed", "Failed"), ("unsent", "Not made yet"), ("attention", "Needs attention")):
            row = self.frame(results)
            row.pack(fill="x", pady=2)
            self.label(row, f"{title} · {counts[title]}").pack(side="left")
            report = job.folder / REPORTS.get(state, "flowclip-job.json")
            action = self.button(row, "Open report", lambda path=report: self.open_local(path, summary))
            action.pack(side="right")
            action.configure(state="normal" if counts[title] and report.is_file() else "disabled")
        self.heading(details, "Run details", "")
        settings = job.record["inputs"]["settings"]
        detail = (
            f"{settings['model']} · {settings['ratio']}\n"
            f"{settings['resolution']} · {settings['duration']} seconds\n\n"
            f"Credits confirmed used · {sum(shot.get('confirmed_cost', 0) for shot in job.shots)}\n"
            f"Profiles used · {len({shot['directory'] for shot in job.shots if 'confirmed_cost' in shot})}"
        )
        self.label(details, detail, justify="left", anchor="nw").pack(fill="both", expand=True)
        bottom = self.frame(summary)
        bottom.pack(fill="x", pady=(12, 0))
        self.button(bottom, "New run", summary.destroy, primary=True).pack(side="right")
        self.button(bottom, "Open save folder", lambda: self.open_local(job.folder, summary)).pack(side="right", padx=8)
        self.label(bottom, str(job.folder), 9, fg=self.muted, wraplength=410, justify="left").pack(side="left")

    def show_interrupted_jobs(self):
        try:
            interrupted = recovery_jobs(self.recovery_index)
        except (OSError, ValueError) as error:
            messagebox.showwarning("FlowClip · Recovery", str(error), parent=self.root)
            return
        if not interrupted:
            return
        review = tk.Toplevel(self.root, bg=self.card, padx=20, pady=18)
        review.title("FlowClip · Interrupted jobs")
        review.transient(self.root)
        self.heading(review, "Review interrupted jobs", "Check the original project and shot before rerunning.")
        for job in interrupted[:8]:
            counts = job.counts()
            row = self.frame(review)
            row.pack(fill="x", pady=4)
            label = f"{job.folder.name} · {counts['Needs attention']} need review"
            self.label(row, label, fg=self.warning).pack(side="left", padx=(0, 8))
            self.button(row, "Open record", lambda path=job.folder / "flowclip-job.json":
                        self.open_local(path, review)).pack(side="right")
        self.button(review, "Done", review.destroy).pack(anchor="e", pady=(8, 0))


if __name__ == "__main__":
    root = tk.Tk()
    FlowClip(root)
    root.mainloop()
