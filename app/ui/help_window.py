import os
import re
import sys
import webbrowser
import tkinter as tk
from tkinter import ttk, messagebox

import config
from app.db import queries
from app.i18n import t, get_language
from app.ui import coach, theme
from app.ui.widgets import ScrollableFrame


class HelpWikiWindow:
    """An integrated Help Wiki and User Guide Viewer dialog.
    
    Dynamically loads USER_GUIDE_<LANG>.md files based on the app's current 
    localization settings, parses headings to build a Treeview TOC sidebar, 
    renders styled text natively via tk.Text tags, and supports full-text searching.
    """
    def __init__(self, parent: tk.Widget):
        self.parent = parent
        self.win = tk.Toplevel(parent)
        self.win.title(t("help_wiki.title", "MedVoiceTrainer Help Wiki"))
        
        # Determine DPI and window size
        try:
            dpi = max(72, round(parent.winfo_fpixels("1i")))
            self.dpi_scale = dpi / 96.0
        except Exception:
            self.dpi_scale = 1.0
            
        width = int(960 * self.dpi_scale)
        height = int(700 * self.dpi_scale)
        
        # Center window relative to parent
        self._center_window(width, height)
        self.win.minsize(int(800 * self.dpi_scale), int(560 * self.dpi_scale))
        self.win.grab_set()
        
        # Mappings for navigation
        self.slug_to_index = {}
        self.node_to_index = {}
        self.search_matches = []
        self.current_match_idx = -1
        # §UI-07 성능 최적화 1 — a search scan on every keystroke is what
        # Android's own bug report called "typing stutters"; debounce so a
        # fast typist only triggers one scan per pause, not one per key.
        self._search_after_id = None
        
        # Fetch font scaling
        try:
            self.user_scale = float(queries.get_setting("font_scale", "1.0"))
        except Exception:
            self.user_scale = 1.0
            
        # Default native names for languages in dropdown. Matches Android's
        # GUIDE_LANG_NAMES (WikiScreen.kt): every bundled guide has a native
        # name (bn/it/th/tr were added upstream in 8d2af47a — before that
        # they showed as "BN (bn)"). A guide for any other code still falls
        # back to "CODE (code)" below (§UI-07 언어 폴백 규칙).
        self.lang_names = {
            "en": "English (en)",
            "ko": "한국어 (ko)",
            "es": "Español (es)",
            "zh": "中文 (zh)",
            "ar": "العربية (ar)",
            "hi": "हिन्दी (hi)",
            "pt": "Português (pt)",
            "tl": "Tagalog (tl)",
            "fr": "Français (fr)",
            "ja": "日本語 (ja)",
            "de": "Deutsch (de)",
            "id": "Bahasa Indonesia (id)",
            "vi": "Tiếng Việt (vi)",
            "ru": "Русский (ru)",
            "bn": "বাংলা (bn)",
            "it": "Italiano (it)",
            "th": "ไทย (th)",
            "tr": "Türkçe (tr)",
        }
        self.selected_lang = get_language() or "en"
        
        self._build_ui()
        self._load_and_render_guide()
        
    def _center_window(self, width: int, height: int) -> None:
        try:
            self.parent.update_idletasks()
            parent_x = self.parent.winfo_rootx()
            parent_y = self.parent.winfo_rooty()
            parent_w = self.parent.winfo_width()
            parent_h = self.parent.winfo_height()
            
            x = parent_x + (parent_w - width) // 2
            y = parent_y + (parent_h - height) // 2
            self.win.geometry(f"{width}x{height}+{max(0, x)}+{max(0, y)}")
        except Exception:
            self.win.geometry(f"{width}x{height}")

    def _build_ui(self) -> None:
        p = theme.PALETTE
        fam = theme.default_font_family()
        base_size = max(8, round(10 * self.user_scale))
        
        self.win.configure(bg=p["bg"])
        
        # --- Top Search Bar ---
        top_bar = tk.Frame(self.win, bg=p["bg"], padx=10, pady=10)
        top_bar.pack(fill=tk.X, side=tk.TOP)
        
        search_lbl = tk.Label(top_bar, text=t("help_wiki.search", "Search:"), 
                              font=(fam, base_size, "bold"), bg=p["bg"], fg=p["text"])
        search_lbl.pack(side=tk.LEFT, padx=(5, 5))
        
        self.search_entry = ttk.Entry(top_bar, font=(fam, base_size))
        self.search_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=5)
        self.search_entry.bind("<KeyRelease>", self._on_search_changed)
        self.search_entry.bind("<Return>", lambda e: self._next_match())
        
        self.prev_btn = ttk.Button(top_bar, text=t("help_wiki.prev", "Previous"), command=self._prev_match, state=tk.DISABLED)
        self.prev_btn.pack(side=tk.LEFT, padx=2)
        
        self.next_btn = ttk.Button(top_bar, text=t("help_wiki.next", "Next"), command=self._next_match, state=tk.DISABLED)
        self.next_btn.pack(side=tk.LEFT, padx=2)
        
        self.search_status = tk.Label(top_bar, text="", font=(fam, base_size), bg=p["bg"], fg=p["text_muted"])
        self.search_status.pack(side=tk.LEFT, padx=(10, 5))

        # UI-07 — the one place "How it works" can be reopened after the
        # first-session primer has already been dismissed once elsewhere.
        how_it_works_btn = ttk.Button(
            top_bar, text=t("help_wiki.how_it_works", "ℹ How it works"),
            command=lambda: coach.how_it_works(self.win))
        how_it_works_btn.pack(side=tk.RIGHT, padx=(5, 0))

        # --- Split Paned Window ---
        paned = ttk.Panedwindow(self.win, orient=tk.HORIZONTAL)
        paned.pack(fill=tk.BOTH, expand=True, padx=10, pady=(0, 10))
        
        # Left pane (Sidebar TOC)
        sidebar_frame = ttk.Frame(paned)
        paned.add(sidebar_frame, weight=1)
        
        toc_lbl = tk.Label(sidebar_frame, text=t("help_wiki.contents", "Table of Contents"), 
                           font=(fam, base_size, "bold"), bg=p["bg"], fg=p["text"], anchor="w")
        toc_lbl.pack(fill=tk.X, pady=(0, 5))
        
        # Treeview for hierarchical TOC
        tree_scroll = ttk.Scrollbar(sidebar_frame, orient=tk.VERTICAL)
        tree_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        
        self.toc_tree = ttk.Treeview(sidebar_frame, show="tree", yscrollcommand=tree_scroll.set)
        self.toc_tree.pack(fill=tk.BOTH, expand=True)
        tree_scroll.config(command=self.toc_tree.yview)
        self.toc_tree.bind("<<TreeviewSelect>>", self._on_toc_select)
        
        # Right pane (Content Viewer)
        content_frame = ttk.Frame(paned)
        paned.add(content_frame, weight=3)
        
        # Text view and scrollbar
        text_scroll = ttk.Scrollbar(content_frame, orient=tk.VERTICAL)
        text_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        
        # Large Text widget styled with brand tokens
        self.text_view = tk.Text(
            content_frame,
            font=(fam, base_size),
            bg=p["surface"],
            fg=p["text"],
            insertbackground=p["text"],
            padx=16,
            pady=16,
            wrap=tk.WORD,
            yscrollcommand=text_scroll.set,
            highlightthickness=1,
            highlightbackground=p["border"]
        )
        self.text_view.pack(fill=tk.BOTH, expand=True)
        text_scroll.config(command=self.text_view.yview)
        
        # Setup tags for Markdown styling
        self._setup_text_tags()
        
        # --- Bottom Status Bar ---
        bottom_bar = tk.Frame(self.win, bg=p["bg"], padx=10, pady=5)
        bottom_bar.pack(fill=tk.X, side=tk.BOTTOM)
        
        # Language Selector Frame
        lang_frame = tk.Frame(bottom_bar, bg=p["bg"])
        lang_frame.pack(side=tk.LEFT)
        
        lang_lbl = tk.Label(lang_frame, text=t("help_wiki.language", "Language:"),
                            font=(fam, base_size), bg=p["bg"], fg=p["text_muted"])
        lang_lbl.pack(side=tk.LEFT, padx=(0, 5))
        
        # Find available languages
        available_codes = self._find_available_guide_languages()
        
        # Build list of display names
        display_names = []
        code_to_display = {}
        self.display_to_code = {}
        
        for code in available_codes:
            name = self.lang_names.get(code, f"{code.upper()} ({code})")
            display_names.append(name)
            code_to_display[code] = name
            self.display_to_code[name] = code
            
        self.lang_var = tk.StringVar()
        self.lang_combo = ttk.Combobox(
            lang_frame, 
            textvariable=self.lang_var, 
            values=display_names, 
            state="readonly", 
            width=15, 
            font=(fam, base_size)
        )
        self.lang_combo.pack(side=tk.LEFT)
        
        # Set default value matching app language or selected language
        default_display = code_to_display.get(self.selected_lang, code_to_display.get("en", display_names[0]))
        self.lang_var.set(default_display)
        
        self.lang_combo.bind("<<ComboboxSelected>>", self._on_language_changed)
        
        close_btn = tk.Button(bottom_bar, text=t("tour.close", "Close"),
                              font=(fam, base_size, "bold"), bg=p["primary_bright"], fg=p["on_primary"],
                              activebackground=p["primary_hover"], relief=tk.FLAT, cursor="hand2",
                              padx=14, pady=5, command=self.win.destroy)
        close_btn.pack(side=tk.RIGHT)
        
    def _setup_text_tags(self) -> None:
        p = theme.PALETTE
        fam = theme.default_font_family()
        fam_mono = "Consolas" if sys.platform.startswith("win") else "Courier"
        
        # Derived font sizes
        base_size = max(8, round(10 * self.user_scale))
        h1_size = max(12, round(16 * self.user_scale))
        h2_size = max(10, round(13 * self.user_scale))
        h3_size = max(9, round(11 * self.user_scale))
        mono_size = max(8, round(9.5 * self.user_scale))
        
        # Tag configuration
        self.text_view.tag_config("H1", font=(fam, h1_size, "bold"), foreground=p["primary"], spacing1=14, spacing2=6)
        self.text_view.tag_config("H2", font=(fam, h2_size, "bold"), foreground=p["primary_dark"], spacing1=12, spacing2=4)
        self.text_view.tag_config("H3", font=(fam, h3_size, "bold"), foreground=p["text"], spacing1=10, spacing2=4)
        
        self.text_view.tag_config("BOLD", font=(fam, base_size, "bold"))
        self.text_view.tag_config("ITALIC", font=(fam, base_size, "italic"))
        self.text_view.tag_config("BOLD_ITALIC", font=(fam, base_size, "bold", "italic"))
        
        self.text_view.tag_config("LIST_ITEM", lmargin1=24, lmargin2=36, spacing1=3, spacing2=2)
        self.text_view.tag_config("BULLET", font=(fam, base_size, "bold"), foreground=p["primary"])
        
        self.text_view.tag_config("QUOTE_TEXT", font=(fam, base_size, "italic"), foreground=p["text_muted"])
        self.text_view.tag_config("QUOTE_BORDER", font=(fam, base_size, "bold"), foreground=p["primary_bright"])
        self.text_view.tag_config("QUOTE_BOX", lmargin1=30, lmargin2=30, spacing1=2, spacing2=2)
        
        self.text_view.tag_config("CODE_BLOCK", font=(fam_mono, mono_size), background=p["bg"],
                                  foreground="#24292e", lmargin1=30, lmargin2=30, spacing1=5, spacing2=5)
        self.text_view.tag_config("INLINE_CODE", font=(fam_mono, mono_size), background=p["bg"], foreground="#b91c1c")
        
        # Default Link base tag style
        self.text_view.tag_config("LINK", font=(fam, base_size, "underline"), foreground="#1d4ed8")
        self.text_view.tag_config("FLASH", background="#fef08a")  # Soft yellow highlight for section jump
        
        # Search Highlights
        self.text_view.tag_config("SEARCH_HIGHLIGHT", background="#fef08a", foreground="#111827")
        self.text_view.tag_config("SEARCH_ACTIVE", background=p["accent"], foreground=p["on_accent"])

    def _guide_dirs(self) -> list[str]:
        """Directories searched for user guides, most authoritative first.

        The root-level USER_GUIDE_EN/KO.md are written for this desktop app
        (sidebar, Preferences, exports). data/guides/ mirrors the Android
        guides (ledger CON-10), which describe a phone UI — bottom navigation,
        app permissions — so they are only used for languages with no desktop
        guide, under a note saying so (see ``_mirrored_guide_note``).
        """
        return [config.BASE_DIR, config.GUIDES_DIR]

    def _is_mirrored_guide(self, path: str) -> bool:
        try:
            return os.path.dirname(os.path.abspath(path)) == os.path.abspath(config.GUIDES_DIR)
        except Exception:
            return False

    @staticmethod
    def _mirrored_guide_note() -> str:
        return t(
            "help_wiki.mirrored_guide_note",
            "> Note: this translation was written for the Android app, so a few "
            "screens differ on desktop — navigation is the left sidebar, settings "
            "are under Preferences, and there are no app permissions to grant. "
            "The English and Korean guides describe the desktop app exactly.",
        )

    def _resolve_guide_path(self) -> str:
        filename = f"USER_GUIDE_{self.selected_lang.upper()}.md"
        for directory in self._guide_dirs():
            path = os.path.join(directory, filename)
            if os.path.exists(path):
                return path

        # Fallback to English guide
        for directory in self._guide_dirs():
            fallback_path = os.path.join(directory, "USER_GUIDE_EN.md")
            if os.path.exists(fallback_path):
                return fallback_path

        # Last resort fallback to README.md
        readme_path = os.path.join(config.BASE_DIR, "README.md")
        return readme_path

    def _load_and_render_guide(self) -> None:
        path = self._resolve_guide_path()
        if not os.path.exists(path):
            self.text_view.config(state=tk.NORMAL)
            self.text_view.insert(tk.END, "Error: User guide file not found.\n")
            self.text_view.config(state=tk.DISABLED)
            return
            
        try:
            with open(path, "r", encoding="utf-8") as f:
                content = f.read()
        except Exception as exc:
            self.text_view.config(state=tk.NORMAL)
            self.text_view.insert(tk.END, f"Error reading guide: {exc}\n")
            self.text_view.config(state=tk.DISABLED)
            return
            
        if self._is_mirrored_guide(path):
            content = self._mirrored_guide_note() + "\n\n" + content
        self._render_markdown(content)

    def _render_markdown(self, markdown_text: str) -> None:
        self.text_view.config(state=tk.NORMAL)
        self.text_view.delete("1.0", tk.END)
        
        # Mappings reset
        self.slug_to_index.clear()
        self.node_to_index.clear()
        
        headers = []
        lines = markdown_text.splitlines()
        in_code_block = False
        code_block_content = []
        
        i = 0
        n_lines = len(lines)
        while i < n_lines:
            line = lines[i]
            
            # Code block toggle
            if line.strip().startswith("```"):
                if in_code_block:
                    block_text = "\n".join(code_block_content) + "\n"
                    self.text_view.insert(tk.END, block_text, "CODE_BLOCK")
                    self.text_view.insert(tk.END, "\n")
                    in_code_block = False
                    code_block_content = []
                else:
                    in_code_block = True
                i += 1
                continue
                
            if in_code_block:
                code_block_content.append(line)
                i += 1
                continue
                
            # Intercept markdown tables
            if "|" in line:
                is_table = False
                if i + 1 < n_lines and "|" in lines[i+1]:
                    sep_line = lines[i+1].strip()
                    if re.match(r'^\|?\s*(:?-+:?\s*\|?\s*)+$', sep_line):
                        is_table = True
                        
                if is_table:
                    table_rows = []
                    while i < n_lines and "|" in lines[i]:
                        table_rows.append(lines[i])
                        i += 1
                    self._render_table_widget(table_rows)
                    continue
            
            # Headers
            if line.startswith("# "):
                title = line[2:].strip()
                # "end-1c", not tk.END: on a still-empty Text widget,
                # index(tk.END) reports "2.0" (Tk's internal phantom trailing
                # line), one line past where the very next insert(tk.END, ...)
                # actually lands — silently mispositioning the TOC's first
                # heading. "end-1c" resolves to the true next-write position
                # on both an empty and a populated widget.
                idx = self.text_view.index("end-1c")
                headers.append((title, idx, 1))
                self.text_view.insert(tk.END, title + "\n", "H1")
                
                # Insert dynamic separator
                self.text_view.insert(tk.END, "\n")
                sep = ttk.Separator(self.text_view, orient=tk.HORIZONTAL)
                self.text_view.window_create(tk.END, window=sep)
                self.text_view.insert(tk.END, "\n\n")
                
                self.slug_to_index[self._slugify(title)] = idx
                
            elif line.startswith("## "):
                title = line[3:].strip()
                # "end-1c", not tk.END: on a still-empty Text widget,
                # index(tk.END) reports "2.0" (Tk's internal phantom trailing
                # line), one line past where the very next insert(tk.END, ...)
                # actually lands — silently mispositioning the TOC's first
                # heading. "end-1c" resolves to the true next-write position
                # on both an empty and a populated widget.
                idx = self.text_view.index("end-1c")
                headers.append((title, idx, 2))
                self.text_view.insert(tk.END, title + "\n", "H2")
                self.slug_to_index[self._slugify(title)] = idx
                
            elif line.startswith("### "):
                title = line[4:].strip()
                # "end-1c", not tk.END: on a still-empty Text widget,
                # index(tk.END) reports "2.0" (Tk's internal phantom trailing
                # line), one line past where the very next insert(tk.END, ...)
                # actually lands — silently mispositioning the TOC's first
                # heading. "end-1c" resolves to the true next-write position
                # on both an empty and a populated widget.
                idx = self.text_view.index("end-1c")
                headers.append((title, idx, 3))
                self.text_view.insert(tk.END, title + "\n", "H3")
                self.slug_to_index[self._slugify(title)] = idx
                
            # Blockquotes
            elif line.startswith("> "):
                quote_content = line[2:].strip()
                self.text_view.insert(tk.END, "  │ ", ("QUOTE_BORDER", "QUOTE_BOX"))
                self._insert_inline_formatted(quote_content, ("QUOTE_TEXT", "QUOTE_BOX"))
                self.text_view.insert(tk.END, "\n", "QUOTE_BOX")
                
            # Bullet Lists
            elif line.strip().startswith("- ") or line.strip().startswith("* "):
                indent = len(line) - len(line.lstrip())
                bullet_content = line.lstrip()[2:]
                self.text_view.insert(tk.END, " " * (indent + 2) + "•  ", ("BULLET", "LIST_ITEM"))
                self._insert_inline_formatted(bullet_content, ("LIST_ITEM",))
                self.text_view.insert(tk.END, "\n")
                
            # Numbered Lists
            elif line.strip() and line.strip()[0].isdigit() and ". " in line[:4]:
                indent = len(line) - len(line.lstrip())
                parts = line.lstrip().split(". ", 1)
                num = parts[0]
                num_content = parts[1]
                self.text_view.insert(tk.END, " " * (indent + 2) + f"{num}.  ", ("BULLET", "LIST_ITEM"))
                self._insert_inline_formatted(num_content, ("LIST_ITEM",))
                self.text_view.insert(tk.END, "\n")
                
            # Horizontal Line Divider
            elif line.strip() == "---" or line.strip() == "***":
                self.text_view.insert(tk.END, "\n")
                sep = ttk.Separator(self.text_view, orient=tk.HORIZONTAL)
                self.text_view.window_create(tk.END, window=sep)
                self.text_view.insert(tk.END, "\n\n")
                
            # Paragraph
            else:
                if line.strip() == "":
                    self.text_view.insert(tk.END, "\n")
                else:
                    self._insert_inline_formatted(line)
                    self.text_view.insert(tk.END, "\n")
            
            i += 1
            
        self.text_view.config(state=tk.DISABLED)
        self._populate_toc(headers)

    def _insert_inline_formatted(self, text: str, base_tags: tuple = ()) -> None:
        """Parses inline formatting (bold, italic, code, links) and inserts chunks."""
        # Pattern group matching: code, bold_italic, bold, italic, link
        pattern = re.compile(
            r'(?P<code>`[^`]+`)|'
            r'(?P<bold_italic>\*\*\*[^*]+\*\*\*)|'
            r'(?P<bold>\*\*[^*]+\*\*)|'
            r'(?P<italic>\*[^*]+\*)|'
            r'(?P<link>\[[^\]]+\]\([^)]+\))'
        )
        
        last_idx = 0
        for match in pattern.finditer(text):
            start, end = match.span()
            # Unmatched segment before formatting
            if start > last_idx:
                pre_text = text[last_idx:start]
                self.text_view.insert(tk.END, pre_text, base_tags)
                
            group_dict = match.groupdict()
            if group_dict['code']:
                content = match.group('code')[1:-1]
                self.text_view.insert(tk.END, content, ("INLINE_CODE",) + base_tags)
                
            elif group_dict['bold_italic']:
                content = match.group('bold_italic')[3:-3]
                self.text_view.insert(tk.END, content, ("BOLD_ITALIC",) + base_tags)
                
            elif group_dict['bold']:
                content = match.group('bold')[2:-2]
                self.text_view.insert(tk.END, content, ("BOLD",) + base_tags)
                
            elif group_dict['italic']:
                content = match.group('italic')[1:-1]
                self.text_view.insert(tk.END, content, ("ITALIC",) + base_tags)
                
            elif group_dict['link']:
                link_match = re.match(r'\[(?P<text>[^\]]+)\]\((?P<url>[^)]+)\)', match.group('link'))
                if link_match:
                    link_text = link_match.group('text')
                    link_url = link_match.group('url')
                    
                    # Create custom tag specific for this link coordinate
                    tag_name = f"link_{self.text_view.index(tk.END).replace('.', '_')}_{start}"
                    
                    self.text_view.tag_config(
                        tag_name,
                        font=self.text_view.tag_cget("LINK", "font"),
                        foreground=self.text_view.tag_cget("LINK", "foreground"),
                        underline=True
                    )
                    # Bind click/hover effects
                    self.text_view.tag_bind(tag_name, "<Button-1>", lambda e, url=link_url: self._on_link_click(url))
                    self.text_view.tag_bind(tag_name, "<Enter>", lambda e: self.text_view.config(cursor="hand2"))
                    self.text_view.tag_bind(tag_name, "<Leave>", lambda e: self.text_view.config(cursor="xterm"))
                    
                    self.text_view.insert(tk.END, link_text, (tag_name,) + base_tags)
                    
            last_idx = end
            
        # Post-match segment
        if last_idx < len(text):
            post_text = text[last_idx:]
            self.text_view.insert(tk.END, post_text, base_tags)

    def _slugify(self, text: str) -> str:
        """Standardizes text to match anchor tags in Markdown."""
        text = text.lower()
        cleaned = ""
        for char in text:
            if char.isalnum() or char in " -_":
                cleaned += char
            elif char == "—":
                cleaned += "-"
        slug = cleaned.replace(" ", "-")
        while "--" in slug:
            slug = slug.replace("--", "-")
        return slug.strip("-")

    def _populate_toc(self, headers: list[tuple[str, str, int]]) -> None:
        # Clear existing Treeview contents
        for child in self.toc_tree.get_children():
            self.toc_tree.delete(child)
            
        last_h1 = ""
        last_h2 = ""
        
        for title, index, level in headers:
            node_id = f"node_{index.replace('.', '_')}"
            self.node_to_index[node_id] = index
            
            # Map hierarchical levels cleanly
            if level == 1:
                last_h1 = self.toc_tree.insert("", tk.END, iid=node_id, text=title, open=True)
                last_h2 = ""
            elif level == 2:
                parent = last_h1 if last_h1 else ""
                last_h2 = self.toc_tree.insert(parent, tk.END, iid=node_id, text=title, open=True)
            elif level == 3:
                parent = last_h2 if last_h2 else (last_h1 if last_h1 else "")
                self.toc_tree.insert(parent, tk.END, iid=node_id, text=title)

    def _on_toc_select(self, event) -> None:
        selected = self.toc_tree.selection()
        if not selected:
            return
        node_id = selected[0]
        if node_id in self.node_to_index:
            idx = self.node_to_index[node_id]
            self._scroll_to_index(idx)

    def _scroll_to_index(self, index: str) -> None:
        self.text_view.see(index)
        self._flash_line(index)

    def _flash_line(self, index: str) -> None:
        line_num = index.split(".")[0]
        start_idx = f"{line_num}.0"
        end_idx = f"{line_num}.end"
        
        self.text_view.tag_add("FLASH", start_idx, end_idx)
        # Remove highlight after 500ms (Android: 500ms fade; tk.Text can't
        # animate the fade, so this matches the duration only).
        self.win.after(500, lambda: self.text_view.tag_remove("FLASH", start_idx, end_idx))

    def _on_link_click(self, url: str) -> None:
        if url.startswith("#"):
            # Internal Anchor Link
            target_slug = url[1:].strip()
            idx = None
            if target_slug in self.slug_to_index:
                idx = self.slug_to_index[target_slug]
            else:
                # Fuzzy/Partial matching fallback
                for slug, index in self.slug_to_index.items():
                    if target_slug in slug or slug in target_slug:
                        idx = index
                        break
            if idx:
                self._scroll_to_index(idx)
        else:
            # External Web Link
            try:
                webbrowser.open(url)
            except Exception:
                pass

    def _on_search_changed(self, event=None) -> None:
        """Debounced (180ms, §UI-07 성능 최적화): a fast typist should trigger
        one scan per pause, not one per keystroke."""
        if self._search_after_id is not None:
            self.win.after_cancel(self._search_after_id)
        # Android 8d2af47a (`searchPending`): while a typed query waits out the
        # debounce, the status line must not keep showing the previous query's
        # count — or a red "No results" for a search that has not run yet.
        try:
            self.search_status.config(text="")
        except (AttributeError, tk.TclError):
            pass
        self._search_after_id = self.win.after(180, self._run_search)

    def _run_search(self) -> None:
        self._search_after_id = None
        query = self.search_entry.get().strip()

        # Clear search tag highlights
        self.text_view.tag_remove("SEARCH_HIGHLIGHT", "1.0", tk.END)
        self.text_view.tag_remove("SEARCH_ACTIVE", "1.0", tk.END)
        self.search_matches.clear()
        self.current_match_idx = -1

        if not query:
            self.search_status.config(text="")
            self.prev_btn.config(state=tk.DISABLED)
            self.next_btn.config(state=tk.DISABLED)
            return

        # Tk 8.6's literal ``nocase`` search segfaults the whole process once
        # the widget holds a non-BMP character (the guide's emoji headings).
        # The regexp engine handles them, so search an escaped pattern and let
        # Tk report the match length (emoji count as two Tk indices).
        pattern = re.escape(query)
        match_len = tk.IntVar(self.win)
        start_pos = "1.0"
        while True:
            pos = self.text_view.search(
                pattern, start_pos, stopindex=tk.END,
                regexp=True, nocase=True, count=match_len)
            if not pos or match_len.get() <= 0:
                break
            end_pos = f"{pos} + {match_len.get()}c"
            self.text_view.tag_add("SEARCH_HIGHLIGHT", pos, end_pos)
            self.search_matches.append((pos, end_pos))
            start_pos = end_pos

        if self.search_matches:
            self.current_match_idx = 0
            self.prev_btn.config(state=tk.NORMAL)
            self.next_btn.config(state=tk.NORMAL)
            self._update_search_match()
        else:
            self.search_status.config(
                text=t("help_wiki.no_results", "No results"), fg="#ef4444")
            self.prev_btn.config(state=tk.DISABLED)
            self.next_btn.config(state=tk.DISABLED)

    def _update_search_match(self) -> None:
        if not self.search_matches:
            return

        self.text_view.tag_remove("SEARCH_ACTIVE", "1.0", tk.END)

        pos, end_pos = self.search_matches[self.current_match_idx]
        self.text_view.tag_add("SEARCH_ACTIVE", pos, end_pos)
        self.text_view.see(pos)

        count = len(self.search_matches)
        self.search_status.config(
            text=t("help_wiki.match_count", "{current} of {total}",
                   current=self.current_match_idx + 1, total=count),
            fg=theme.PALETTE["text_muted"]
        )

    def _next_match(self) -> None:
        if not self.search_matches:
            return
        self.current_match_idx = (self.current_match_idx + 1) % len(self.search_matches)
        self._update_search_match()

    def _prev_match(self) -> None:
        if not self.search_matches:
            return
        self.current_match_idx = (self.current_match_idx - 1) % len(self.search_matches)
        self._update_search_match()

    def _find_available_guide_languages(self) -> list[str]:
        """Scan the guide directories for files named USER_GUIDE_*.md."""
        codes = []
        for directory in self._guide_dirs():
            try:
                names = os.listdir(directory)
            except OSError:
                continue
            for name in names:
                if name.upper().startswith("USER_GUIDE_") and name.lower().endswith(".md"):
                    parts = name.split("_")
                    if len(parts) >= 3:
                        # Extract "KO" from "USER_GUIDE_KO.md"
                        code = parts[2][:-3].lower()
                        codes.append(code)

        # Fallbacks to guarantee basic languages
        if "en" not in codes:
            codes.append("en")
        if "ko" not in codes and os.path.exists(os.path.join(config.BASE_DIR, "USER_GUIDE_KO.md")):
            codes.append("ko")

        return sorted(list(set(codes)))

    def _on_language_changed(self, event=None) -> None:
        """Triggered when the language combo selection changes."""
        selected_display = self.lang_var.get()
        code = self.display_to_code.get(selected_display, "en")
        
        if code != self.selected_lang:
            self.selected_lang = code

            # Clear any active search query and highlights, and drop a
            # pending debounced scan so it can't fire against the guide this
            # switch is about to replace.
            if self._search_after_id is not None:
                self.win.after_cancel(self._search_after_id)
                self._search_after_id = None
            self.search_entry.delete(0, tk.END)
            self.search_status.config(text="")
            self.prev_btn.config(state=tk.DISABLED)
            self.next_btn.config(state=tk.DISABLED)
            self.search_matches.clear()
            self.current_match_idx = -1
            
            # Re-load and re-render document
            self._load_and_render_guide()

    def _split_table_row(self, row_text: str) -> list[str]:
        row_text = row_text.strip()
        if row_text.startswith("|"):
            row_text = row_text[1:]
        if row_text.endswith("|"):
            row_text = row_text[:-1]
        return [cell.strip() for cell in row_text.split("|")]

    def _render_table_widget(self, table_rows: list[str]) -> None:
        p = theme.PALETTE
        fam = theme.default_font_family()
        base_size = max(8, round(10 * self.user_scale))
        
        # 1. Parse header and alignment row
        headers = self._split_table_row(table_rows[0])
        align_row = self._split_table_row(table_rows[1])
        num_cols = len(headers)
        
        alignments = []
        for cell in align_row:
            cell = cell.strip()
            if cell.startswith(":") and cell.endswith(":"):
                alignments.append("center")
            elif cell.endswith(":"):
                alignments.append("right")
            else:
                alignments.append("left")
                
        # 2. Parse body rows
        body_rows = []
        for row_text in table_rows[2:]:
            cells = self._split_table_row(row_text)
            # Pad or truncate cells to match columns count
            while len(cells) < num_cols:
                cells.append("")
            if len(cells) > num_cols:
                cells = cells[:num_cols]
            body_rows.append(cells)
            
        # 3. Create Grid Frame
        # border color is grid lines background
        table_frame = tk.Frame(self.text_view, bg=p["border"], bd=0, padx=1, pady=1)
        
        # Header Row
        for col_idx, header_text in enumerate(headers):
            align = alignments[col_idx] if col_idx < len(alignments) else "left"
            anchor_map = {"left": "w", "center": "center", "right": "e"}
            justify_map = {"left": tk.LEFT, "center": tk.CENTER, "right": tk.RIGHT}
            
            cell_frame = tk.Frame(table_frame, bg=p["primary"])
            cell_frame.grid(row=0, column=col_idx, sticky="nsew", padx=1, pady=1)
            
            self._render_cell(
                cell_frame, 
                header_text, 
                p["primary"], 
                anchor_map[align], 
                justify_map[align], 
                is_header=True
            )
            
        # Body Rows
        for row_idx, row_cells in enumerate(body_rows):
            # Zebra striping
            bg_color = p["surface"] if row_idx % 2 == 0 else p["bg"]
            
            for col_idx, cell_text in enumerate(row_cells):
                align = alignments[col_idx] if col_idx < len(alignments) else "left"
                anchor_map = {"left": "w", "center": "center", "right": "e"}
                justify_map = {"left": tk.LEFT, "center": tk.CENTER, "right": tk.RIGHT}
                
                cell_frame = tk.Frame(table_frame, bg=bg_color)
                cell_frame.grid(row=row_idx + 1, column=col_idx, sticky="nsew", padx=1, pady=1)
                
                self._render_cell(
                    cell_frame, 
                    cell_text, 
                    bg_color, 
                    anchor_map[align], 
                    justify_map[align], 
                    is_header=False
                )
                
        # Configure columns to distribute width evenly
        for col_idx in range(num_cols):
            table_frame.grid_columnconfigure(col_idx, weight=1)
            
        # Insert table frame window inline into the text widget
        self.text_view.insert(tk.END, "\n")
        self.text_view.window_create(tk.END, window=table_frame)
        self.text_view.insert(tk.END, "\n\n")

    def _render_cell(self, parent, text, bg, anchor, justify, is_header=False):
        p = theme.PALETTE
        fam = theme.default_font_family()
        base_size = max(8, round(10 * self.user_scale))
        
        text = text.strip()
        
        fg = p["on_primary"] if is_header else p["text"]
        font_style = (fam, base_size, "bold") if is_header else (fam, base_size)
        cursor = ""
        is_link = False
        link_url = ""
        
        # Check bold formatting **text**
        if text.startswith("**") and text.endswith("**"):
            text = text[2:-2].strip()
            if not is_header:
                font_style = (fam, base_size, "bold")
                
        # Check link formatting [text](url)
        link_match = re.match(r'^\[(?P<txt>[^\]]+)\]\((?P<url>[^)]+)\)$', text)
        if link_match:
            text = link_match.group("txt")
            link_url = link_match.group("url")
            is_link = True
            fg = "#1d4ed8" if not is_header else fg
            font_style = (fam, base_size, "underline")
            cursor = "hand2"
            
        lbl = tk.Label(
            parent,
            text=text,
            font=font_style,
            bg=bg,
            fg=fg,
            anchor=anchor,
            justify=justify,
            padx=10,
            pady=8,
            cursor=cursor,
            wraplength=int(180 * self.dpi_scale) # scale wrap-width dynamically
        )
        lbl.pack(fill=tk.BOTH, expand=True)
        
        if is_link:
            lbl.bind("<Button-1>", lambda e, url=link_url: self._on_link_click(url))
            lbl.bind("<Enter>", lambda e, l=lbl: l.config(fg="#2563eb"))
            lbl.bind("<Leave>", lambda e, l=lbl: l.config(fg="#1d4ed8"))
