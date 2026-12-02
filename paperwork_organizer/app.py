import os
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Dict, List

# Ensure local imports work regardless of current working directory
sys.path.insert(0, str(Path(__file__).resolve().parent))

from organizer import FOLDER_PATTERNS, PaperworkOrganizer, compute_destination_path


DARK_BG = '#0b1329'
PANEL_BG = '#0f172a'
CARD_BG = '#1e293b'
TEXT_FG = '#f8fafc'
MUTED_FG = '#94a3b8'
ACCENT = '#38bdf8'
GREEN = '#059669'
AMBER = '#d97706'
RED = '#dc2626'


class PaperworkApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title('Paperwork Photo Auto-Organizer — OCR Filing Assistant')
        self.geometry('1180x740')
        self.minsize(920, 600)
        self.configure(bg=DARK_BG)

        self.organizer = PaperworkOrganizer()
        self.organizer.ensure_folders()
        self.scanned_items: List[Dict[str, str]] = []
        self.is_watching = False

        self._setup_styles()
        self._build_ui()
        self._refresh_index_table()
        self.protocol('WM_DELETE_WINDOW', self._on_close)

    def _setup_styles(self):
        style = ttk.Style(self)
        try:
            style.theme_use('clam')
        except Exception:
            pass
        style.configure('TNotebook', background=DARK_BG, borderwidth=0)
        style.configure('TNotebook.Tab', background=CARD_BG, foreground=MUTED_FG, padding=(14, 7), font=('Segoe UI', 10, 'bold'))
        style.map('TNotebook.Tab', background=[('selected', '#0284c7')], foreground=[('selected', '#ffffff')])

        style.configure(
            'Treeview',
            background=PANEL_BG,
            foreground=TEXT_FG,
            fieldbackground=PANEL_BG,
            rowheight=28,
            font=('Segoe UI', 9),
            borderwidth=0,
        )
        style.configure(
            'Treeview.Heading',
            background=CARD_BG,
            foreground=ACCENT,
            font=('Segoe UI', 9, 'bold'),
            relief='flat',
        )
        style.map('Treeview', background=[('selected', '#0369a1')], foreground=[('selected', '#ffffff')])

    def _build_ui(self):
        # Top Header
        hdr = tk.Frame(self, bg='#080e1e', padx=16, pady=12)
        hdr.pack(fill='x')
        tk.Label(
            hdr,
            text='📄 Paperwork Photo Auto-Organizer',
            bg='#080e1e',
            fg=ACCENT,
            font=('Segoe UI', 15, 'bold'),
        ).pack(side='left')
        tk.Label(
            hdr,
            text='Drop phone or camera photos of papers into Inbox -> auto-reads Company, Header, Title & Date (Offline Windows OCR)',
            bg='#080e1e',
            fg=MUTED_FG,
            font=('Segoe UI', 9),
        ).pack(side='left', padx=(14, 0))

        # Folder & Settings Bar
        cfg_frame = tk.Frame(self, bg=PANEL_BG, padx=14, pady=10, highlightbackground='#1e293b', highlightthickness=1)
        cfg_frame.pack(fill='x', padx=12, pady=(10, 6))

        # Row 1: Inbox Folder
        r1 = tk.Frame(cfg_frame, bg=PANEL_BG)
        r1.pack(fill='x', pady=3)
        tk.Label(r1, text='📥 Inbox Folder:', bg=PANEL_BG, fg=TEXT_FG, font=('Segoe UI', 9, 'bold'), width=16, anchor='w').pack(side='left')
        self.inbox_var = tk.StringVar(value=self.organizer.config['inbox_dir'])
        tk.Entry(r1, textvariable=self.inbox_var, bg='#020617', fg=TEXT_FG, insertbackground=TEXT_FG, relief='flat', font=('Segoe UI', 9)).pack(side='left', fill='x', expand=True, padx=6, ipady=4)
        self._btn(r1, 'Browse...', self._pick_inbox, CARD_BG).pack(side='left', padx=3)
        self._btn(r1, 'Open Folder', lambda: self._open_path(self.inbox_var.get()), CARD_BG).pack(side='left', padx=3)

        # Row 2: Organized Output Folder
        r2 = tk.Frame(cfg_frame, bg=PANEL_BG)
        r2.pack(fill='x', pady=3)
        tk.Label(r2, text='🗂️ Organized Folder:', bg=PANEL_BG, fg=TEXT_FG, font=('Segoe UI', 9, 'bold'), width=16, anchor='w').pack(side='left')
        self.out_var = tk.StringVar(value=self.organizer.config['output_dir'])
        tk.Entry(r2, textvariable=self.out_var, bg='#020617', fg=TEXT_FG, insertbackground=TEXT_FG, relief='flat', font=('Segoe UI', 9)).pack(side='left', fill='x', expand=True, padx=6, ipady=4)
        self._btn(r2, 'Browse...', self._pick_output, CARD_BG).pack(side='left', padx=3)
        self._btn(r2, 'Open Folder', lambda: self._open_path(self.out_var.get()), CARD_BG).pack(side='left', padx=3)

        # Row 3: Pattern, Move/Copy, Action Buttons
        r3 = tk.Frame(cfg_frame, bg=PANEL_BG)
        r3.pack(fill='x', pady=(8, 2))

        tk.Label(r3, text='📁 Folder Layout:', bg=PANEL_BG, fg=TEXT_FG, font=('Segoe UI', 9, 'bold')).pack(side='left')
        self.pattern_var = tk.StringVar(value=self.organizer.config.get('pattern', 'Company / Header'))
        pattern_cb = ttk.Combobox(r3, textvariable=self.pattern_var, values=list(FOLDER_PATTERNS.keys()), state='readonly', width=24)
        pattern_cb.pack(side='left', padx=(6, 14))
        pattern_cb.bind('<<ComboboxSelected>>', lambda e: self._on_settings_changed())

        self.move_var = tk.BooleanVar(value=bool(self.organizer.config.get('move_files', False)))
        tk.Checkbutton(
            r3,
            text='Move originals (uncheck to Copy safely)',
            variable=self.move_var,
            command=self._on_settings_changed,
            bg=PANEL_BG,
            fg='#cbd5e1',
            selectcolor='#020617',
            activebackground=PANEL_BG,
            activeforeground=TEXT_FG,
            font=('Segoe UI', 9, 'bold'),
        ).pack(side='left', padx=(0, 14))

        self.btn_watch = self._btn(r3, '👁️ Auto-Watch: OFF', self._toggle_watch, CARD_BG)
        self.btn_watch.pack(side='right', padx=4)
        self._btn(r3, '↩️ Undo Last Batch', self._undo_last, '#475569').pack(side='right', padx=4)
        self._btn(r3, '⚡ Organize Now', self._organize_now, GREEN).pack(side='right', padx=4)
        self._btn(r3, '🔍 Scan & Preview', self._scan_preview, '#0284c7').pack(side='right', padx=4)

        # Notebook Tabs
        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill='both', expand=True, padx=12, pady=(4, 6))

        # Tab 1: Inbox Preview & Organize
        tab_inbox = tk.Frame(self.notebook, bg=DARK_BG)
        self.notebook.add(tab_inbox, text='📥 Inbox Preview & Auto-Organize')

        hint = tk.Label(
            tab_inbox,
            text='Tip: Click "Scan & Preview" to inspect OCR results first. Double-click any row to edit Company, Header, Title, or Date before organizing.',
            bg=DARK_BG,
            fg=MUTED_FG,
            font=('Segoe UI', 8.5),
            anchor='w',
        )
        hint.pack(fill='x', padx=4, pady=(6, 4))

        cols = ('filename', 'company', 'header', 'title', 'date', 'status', 'dest_path')
        self.preview_tree = ttk.Treeview(tab_inbox, columns=cols, show='headings', selectmode='browse')
        headers = {
            'filename': ('Original File', 150),
            'company': ('Company', 170),
            'header': ('Header / Category', 135),
            'title': ('Title', 190),
            'date': ('Date', 95),
            'status': ('Status', 75),
            'dest_path': ('Destination Path', 320),
        }
        for col, (label, width) in headers.items():
            self.preview_tree.heading(col, text=label)
            self.preview_tree.column(col, width=width, anchor='w')

        sb_y = ttk.Scrollbar(tab_inbox, orient='vertical', command=self.preview_tree.yview)
        self.preview_tree.configure(yscrollcommand=sb_y.set)
        self.preview_tree.pack(side='left', fill='both', expand=True)
        sb_y.pack(side='right', fill='y')
        self.preview_tree.bind('<Double-1>', self._edit_selected_preview_row)

        # Tab 2: Searchable Organized Index
        tab_index = tk.Frame(self.notebook, bg=DARK_BG)
        self.notebook.add(tab_index, text='🔎 Search Organized Papers')

        search_bar = tk.Frame(tab_index, bg=DARK_BG, pady=6)
        search_bar.pack(fill='x', padx=4)
        tk.Label(search_bar, text='Search papers (company, title, date, or any text on the page):', bg=DARK_BG, fg=TEXT_FG, font=('Segoe UI', 9, 'bold')).pack(side='left')
        self.search_var = tk.StringVar()
        self.search_var.trace_add('write', lambda *_: self._refresh_index_table())
        tk.Entry(search_bar, textvariable=self.search_var, bg='#020617', fg=TEXT_FG, insertbackground=TEXT_FG, relief='flat', font=('Segoe UI', 9.5)).pack(side='left', fill='x', expand=True, padx=10, ipady=4)
        self._btn(search_bar, 'Refresh', self._refresh_index_table, CARD_BG).pack(side='right')

        idx_cols = ('date', 'company', 'header', 'title', 'dest_path')
        self.index_tree = ttk.Treeview(tab_index, columns=idx_cols, show='headings', selectmode='browse')
        idx_headers = {
            'date': ('Date', 95),
            'company': ('Company', 180),
            'header': ('Header / Category', 145),
            'title': ('Title', 220),
            'dest_path': ('File Path (Double-click to Open)', 460),
        }
        for col, (label, width) in idx_headers.items():
            self.index_tree.heading(col, text=label)
            self.index_tree.column(col, width=width, anchor='w')

        idx_sb = ttk.Scrollbar(tab_index, orient='vertical', command=self.index_tree.yview)
        self.index_tree.configure(yscrollcommand=idx_sb.set)
        self.index_tree.pack(side='left', fill='both', expand=True)
        idx_sb.pack(side='right', fill='y')
        self.index_tree.bind('<Double-1>', self._open_selected_index_file)

        # Status Bar
        self.status_var = tk.StringVar(value='Ready. Drop photos into your Inbox folder and click "Scan & Preview" or "Organize Now".')
        status_bar = tk.Label(self, textvariable=self.status_var, bg='#080e1e', fg='#34d399', font=('Segoe UI', 9, 'bold'), anchor='w', padx=14, pady=7)
        status_bar.pack(fill='x')

    def _btn(self, parent, text, cmd, bg):
        return tk.Button(
            parent,
            text=text,
            command=cmd,
            bg=bg,
            fg='#ffffff',
            activebackground='#0369a1',
            activeforeground='#ffffff',
            relief='flat',
            font=('Segoe UI', 9, 'bold'),
            padx=10,
            pady=5,
            cursor='hand2',
        )

    def _open_path(self, path_str: str):
        p = Path(path_str)
        p.mkdir(parents=True, exist_ok=True)
        os.startfile(str(p))

    def _pick_inbox(self):
        chosen = filedialog.askdirectory(initialdir=self.inbox_var.get(), title='Select Inbox Folder for Phone/Camera Photos')
        if chosen:
            self.inbox_var.set(chosen)
            self._on_settings_changed()

    def _pick_output(self):
        chosen = filedialog.askdirectory(initialdir=self.out_var.get(), title='Select Organized Output Folder')
        if chosen:
            self.out_var.set(chosen)
            self._on_settings_changed()

    def _on_settings_changed(self):
        self.organizer.config['inbox_dir'] = self.inbox_var.get().strip()
        self.organizer.config['output_dir'] = self.out_var.get().strip()
        self.organizer.config['pattern'] = self.pattern_var.get()
        self.organizer.config['move_files'] = bool(self.move_var.get())
        self.organizer.save_config()
        self.organizer.ensure_folders()
        # Recompute preview destinations if items are loaded
        out_root = Path(self.organizer.config['output_dir'])
        pattern = self.organizer.config['pattern']
        for it in self.scanned_items:
            ext = Path(it['source_path']).suffix
            it['dest_path'] = str(compute_destination_path(out_root, it, pattern, ext))
        self._render_preview_table()
        self._refresh_index_table()

    def _render_preview_table(self):
        self.preview_tree.delete(*self.preview_tree.get_children())
        for idx, it in enumerate(self.scanned_items):
            self.preview_tree.insert('', 'end', iid=str(idx), values=(
                it.get('filename', ''),
                it.get('company', ''),
                it.get('header', ''),
                it.get('title', ''),
                it.get('date', ''),
                it.get('status', 'Ready'),
                it.get('dest_path', ''),
            ))

    def _scan_preview(self):
        self._on_settings_changed()
        self.status_var.set('Scanning Inbox photos with Windows OCR...')

        def _worker():
            items = self.organizer.scan_inbox(
                progress_cb=lambda i, n, name: self.after(0, lambda: self.status_var.set(f'Reading {i}/{n}: {name}...'))
            )
            def _done():
                self.scanned_items = items
                self._render_preview_table()
                if not items:
                    self.status_var.set(f'Inbox is empty. Drop paper photos or PDFs into: {self.organizer.config["inbox_dir"]}')
                else:
                    self.status_var.set(f'Scanned {len(items)} paper(s). Review or double-click any row to edit, then click "Organize Now".')
            self.after(0, _done)

        threading.Thread(target=_worker, daemon=True).start()

    def _organize_now(self):
        self._on_settings_changed()
        if not self.scanned_items:
            # Scan and organize directly in one step
            self.status_var.set('Scanning & organizing Inbox papers...')
            def _worker():
                items = self.organizer.scan_inbox(
                    progress_cb=lambda i, n, name: self.after(0, lambda: self.status_var.set(f'OCR reading {i}/{n}: {name}...'))
                )
                if not items:
                    self.after(0, lambda: self.status_var.set(f'No supported photos or PDFs found in {self.organizer.config["inbox_dir"]}'))
                    return
                done = self.organizer.organize_items(
                    items,
                    progress_cb=lambda i, n, name: self.after(0, lambda: self.status_var.set(f'Filing {i}/{n}: {name}...'))
                )
                def _finish():
                    self.scanned_items = done
                    self._render_preview_table()
                    self._refresh_index_table()
                    self.status_var.set(f'Done! Organized {len(done)} paper(s) into {self.organizer.config["output_dir"]}')
                self.after(0, _finish)
            threading.Thread(target=_worker, daemon=True).start()
            return

        # Organize already-previewed (and possibly user-edited) items
        items_to_run = [it for it in self.scanned_items if it.get('status') not in ('Moved', 'Copied')]
        if not items_to_run:
            items_to_run = self.scanned_items

        def _worker2():
            done = self.organizer.organize_items(
                items_to_run,
                progress_cb=lambda i, n, name: self.after(0, lambda: self.status_var.set(f'Filing {i}/{n}: {name}...'))
            )
            def _finish2():
                self._render_preview_table()
                self._refresh_index_table()
                self.status_var.set(f'Organized {len(done)} paper(s) into {self.organizer.config["output_dir"]}')
            self.after(0, _finish2)

        threading.Thread(target=_worker2, daemon=True).start()

    def _undo_last(self):
        undone = self.organizer.undo_last_batch()
        if undone == 0:
            messagebox.showinfo('Undo', 'Nothing to undo from the last batch.')
        else:
            self.status_var.set(f'Undid {undone} file operation(s) from the last batch.')
            self._refresh_index_table()

    def _toggle_watch(self):
        self._on_settings_changed()
        if self.is_watching:
            self.organizer.stop_watching()
            self.is_watching = False
            self.btn_watch.configure(text='👁️ Auto-Watch: OFF', bg=CARD_BG)
            self.status_var.set('Auto-Watch stopped.')
        else:
            self.is_watching = True
            self.btn_watch.configure(text='🟢 Auto-Watch: ON', bg=AMBER)
            self.status_var.set(f'Auto-Watch ACTIVE — drop photos into {self.organizer.config["inbox_dir"]} and they will file automatically!')
            self.organizer.start_watching(on_processed=self._on_watch_processed)

    def _on_watch_processed(self, items: List[Dict[str, str]]):
        def _ui():
            self.scanned_items = items + self.scanned_items[:50]
            self._render_preview_table()
            self._refresh_index_table()
            self.status_var.set(f'Auto-Watch filed {len(items)} new paper(s)!')
        self.after(0, _ui)

    def _edit_selected_preview_row(self, _event=None):
        sel = self.preview_tree.selection()
        if not sel:
            return
        idx = int(sel[0])
        if idx < 0 or idx >= len(self.scanned_items):
            return
        item = self.scanned_items[idx]

        dlg = tk.Toplevel(self)
        dlg.title(f'Edit Metadata — {item.get("filename", "")}')
        dlg.geometry('520x340')
        dlg.configure(bg=DARK_BG)
        dlg.transient(self)
        dlg.grab_set()

        fields = [
            ('Company:', 'company'),
            ('Header / Category:', 'header'),
            ('Title:', 'title'),
            ('Date (YYYY-MM-DD):', 'date'),
        ]
        vars_map = {}
        for label, key in fields:
            row = tk.Frame(dlg, bg=DARK_BG, padx=16, pady=6)
            row.pack(fill='x')
            tk.Label(row, text=label, bg=DARK_BG, fg=TEXT_FG, font=('Segoe UI', 9, 'bold'), width=18, anchor='w').pack(side='left')
            v = tk.StringVar(value=item.get(key, ''))
            vars_map[key] = v
            tk.Entry(row, textvariable=v, bg='#020617', fg=TEXT_FG, insertbackground=TEXT_FG, relief='flat', font=('Segoe UI', 10)).pack(side='left', fill='x', expand=True, ipady=5)

        def _save():
            for key, v in vars_map.items():
                item[key] = v.get().strip()
            item['year'] = item['date'][:4] if len(item.get('date', '')) >= 4 else item.get('year', '')
            out_root = Path(self.organizer.config['output_dir'])
            ext = Path(item['source_path']).suffix
            item['dest_path'] = str(compute_destination_path(out_root, item, self.organizer.config['pattern'], ext))
            item['status'] = 'Edited'
            self._render_preview_table()
            dlg.destroy()

        btns = tk.Frame(dlg, bg=DARK_BG, pady=14)
        btns.pack(fill='x')
        self._btn(btns, '✓ Save Changes', _save, GREEN).pack(side='right', padx=16)
        self._btn(btns, 'Cancel', dlg.destroy, CARD_BG).pack(side='right')

    def _refresh_index_table(self):
        self.index_tree.delete(*self.index_tree.get_children())
        query = (self.search_var.get() or '').strip().lower()
        rows = self.organizer.load_index()
        for idx, row in enumerate(reversed(rows)):
            hay = ' '.join([
                row.get('company', ''),
                row.get('header', ''),
                row.get('title', ''),
                row.get('date', ''),
                row.get('ocr_text', ''),
                row.get('dest_path', ''),
            ]).lower()
            if query and query not in hay:
                continue
            self.index_tree.insert('', 'end', iid=f'idx_{idx}', values=(
                row.get('date', ''),
                row.get('company', ''),
                row.get('header', ''),
                row.get('title', ''),
                row.get('dest_path', ''),
            ))

    def _open_selected_index_file(self, _event=None):
        sel = self.index_tree.selection()
        if not sel:
            return
        vals = self.index_tree.item(sel[0], 'values')
        if vals and len(vals) >= 5:
            fpath = vals[4]
            if os.path.exists(fpath):
                os.startfile(fpath)
            else:
                messagebox.showwarning('Missing File', f'File not found:\n{fpath}')

    def _on_close(self):
        self.organizer.stop_watching()
        self.destroy()


if __name__ == '__main__':
    app = PaperworkApp()
    app.mainloop()
