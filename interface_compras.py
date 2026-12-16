"""Apresentação da conferência no padrão visual do Fotos por SKU."""
from pathlib import Path
import tkinter as tk
from tkinter import messagebox, ttk

BACKGROUND = '#f1f1f2'
INK = '#19191c'
MUTED = '#595961'
ACCENT = '#c60e2a'
LINE = '#dedee2'
BLACK = '#101011'
BOLD = 'Segoe UI Semibold'


def brand(parent):
    label = tk.Label(parent, text='SYMA', bg=BLACK, fg='white', font=(BOLD, 18))
    try:
        from PIL import Image, ImageTk
        with Image.open(Path(__file__).with_name('syma-logo.webp')) as logo:
            # Reproduz o recorte do símbolo colorido e o texto branco da extensão.
            image = logo.convert('RGBA')
            start = round(image.width * .32)
            image.paste((255, 255, 255), (start, 0, image.width, image.height))
            image.putalpha(logo.convert('RGBA').getchannel('A'))
            label.image = ImageTk.PhotoImage(image.resize((108, 36), Image.Resampling.LANCZOS))
            label.configure(image=label.image)
    except (ImportError, OSError):
        pass
    return label


class PurchaseView:
    def __init__(self, window, select, resume, cancel):
        window.title('Conferência de Compras')
        window.geometry('920x640')
        window.minsize(600, 400)
        window.configure(bg=BACKGROUND)
        header = tk.Frame(window, bg=BLACK, padx=30, pady=13)
        header.pack(fill='x')
        brand(header).pack(side='left')
        tk.Frame(header, width=1, height=24, bg='#555555').pack(side='left', padx=16)
        tk.Label(header, text='Conferência de Compras', font=(BOLD, 12),
                 bg=BLACK, fg='white').pack(side='left')
        tk.Frame(window, bg=ACCENT, height=3).pack(fill='x')

        main = tk.Frame(window, bg=BACKGROUND, padx=30, pady=20)
        main.pack(fill='both', expand=True)
        panel = tk.Frame(main, bg='white', highlightbackground=LINE, highlightthickness=1)
        panel.pack(fill='x')
        tk.Frame(panel, bg=ACCENT, width=4).pack(side='left', fill='y')
        controls = tk.Frame(panel, bg='white')
        controls.pack(side='right', padx=16, pady=14)
        style = ttk.Style(window)
        style.theme_use('clam')
        for name, color, hover, foreground in (
                ('Primary', ACCENT, '#a20b23', 'white'),
                ('Secondary', BACKGROUND, LINE, INK)):
            key = name + '.TButton'
            style.configure(key, font=(BOLD, 10), padding=(13, 8), relief='flat',
                            background=color, foreground=foreground, borderwidth=0)
            style.map(key, background=[('disabled', LINE), ('active', hover)],
                      foreground=[('disabled', MUTED)])
        self.button = ttk.Button(controls, text='Selecionar XML', command=select, style='Primary.TButton')
        self.button.pack(side='right')
        self.resume_button = ttk.Button(controls, text='Continuar', command=resume, style='Secondary.TButton')
        self.cancel_button = ttk.Button(controls, text='Cancelar', command=cancel, style='Secondary.TButton')
        info = tk.Frame(panel, bg='white')
        info.pack(fill='x', expand=True, padx=16, pady=14)
        self.title = tk.Label(info, text='Nota fiscal', font=(BOLD, 13), anchor='w', bg='white', fg=INK)
        self.title.pack(fill='x')
        self.detail = tk.Label(info, text='Selecione o XML da NF-e para buscar os pedidos no Intersig.',
                               anchor='w', justify='left', font=('Segoe UI', 10), bg='white', fg=MUTED)
        self.detail.pack(fill='x')
        info.bind('<Configure>', lambda event: self.detail.configure(wraplength=max(100, event.width - 6)))
        style.configure('Search.Horizontal.TProgressbar', background=ACCENT, troughcolor=LINE,
                        borderwidth=0, thickness=12)
        self.progress_bar_frame = tk.Frame(main, bg=BACKGROUND)
        self.progress = ttk.Progressbar(self.progress_bar_frame, mode='indeterminate',
                                        style='Search.Horizontal.TProgressbar')
        self.progress_label = tk.Label(self.progress_bar_frame, text='', font=(BOLD, 10),
                                       bg=BACKGROUND, fg=INK, width=5, anchor='e')
        self._progress_running = False
        self._progress_mode = 'indeterminate'
        self.section_bar = tk.Frame(main, bg=BACKGROUND)
        self.section_bar.pack(fill='x', pady=(18, 10))
        self.section = tk.Label(self.section_bar, text='Resultado da conferência', bg=BACKGROUND, fg=INK,
                                font=(BOLD, 15), anchor='w')
        self.section.pack(side='left', fill='x', expand=True)
        self.copy_button = ttk.Button(self.section_bar, text='Copiar resultado', command=self.copy_result,
                                     style='Secondary.TButton')
        self.diag_button = ttk.Button(self.section_bar, text='Diagnóstico', command=self.open_diagnostic_folder,
                                      style='Secondary.TButton')
        self.empty = tk.Canvas(main, bg=BACKGROUND, height=155, highlightthickness=0)
        self.empty.pack(fill='x')
        self.empty.bind('<Configure>', self.draw_empty)
        self.pane = tk.Frame(main, bg=BACKGROUND)
        self.text = tk.Text(self.pane, wrap='word', relief='flat', highlightthickness=0, borderwidth=0,
                            background=BACKGROUND, font=('Segoe UI', 11), cursor='xterm')
        scroll = ttk.Scrollbar(self.pane, command=self.text.yview)
        self.text.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        self.text.pack(fill='both', expand=True)
        for tag, face, size, color, fill in (
                ('heading', BOLD, 13, INK, 'white'),
                ('action', BOLD, 11, '#824400', '#fff8e9'),
                ('body', 'Segoe UI', 11, INK, 'white'),
                ('note', 'Segoe UI', 10, MUTED, 'white'),
                ('warning', BOLD, 10, '#872c38', '#fcebee'),
                ('success', BOLD, 11, '#1b613c', '#e9f7ef')):
            self.text.tag_configure(tag, font=(face, size), foreground=color, background=fill,
                                    lmargin1=16, lmargin2=16, rmargin=16, spacing1=10, spacing3=10)
        self.text.tag_configure('gap', font=('Segoe UI', 9), background=BACKGROUND)

    def draw_empty(self, event):
        canvas = self.empty
        canvas.delete('all')
        x = event.width // 2
        canvas.create_rectangle(1, 1, event.width - 2, event.height - 2, outline='#bfc0c9', dash=(5, 4))
        canvas.create_polygon(x-16, 30, x+5, 30, x+16, 41, x+16, 71, x-16, 71,
                              fill='white', outline=ACCENT, width=2)
        canvas.create_line(x+5, 30, x+5, 41, x+16, 41, fill=ACCENT, width=2)
        canvas.create_text(x, 55, text='XML', fill=ACCENT, font=(BOLD, 9))
        canvas.create_text(x, 100, text='Os pedidos e as diferenças vão aparecer aqui.',
                           fill=MUTED, font=('Segoe UI', 11))

    def copy_result(self):
        body = self.text.get('1.0', 'end-1c').rstrip()
        content = self.title.cget('text') + '\n\n' + body
        try:
            self.text.clipboard_clear()
            self.text.clipboard_append(content)
        except tk.TclError:
            messagebox.showerror('Área de transferência', 'O Windows não permitiu copiar o resultado.',
                                 parent=self.text.winfo_toplevel())
            return
        self.copy_button.configure(text='Copiado')

    def open_diagnostic_folder(self):
        import os
        from diagnostico import pasta_diagnostico

        pasta = pasta_diagnostico()
        try:
            pasta.mkdir(parents=True, exist_ok=True)
            os.startfile(str(pasta))
        except OSError:
            messagebox.showerror('Diagnóstico', f'Não foi possível abrir a pasta de diagnóstico:\n{pasta}',
                                 parent=self.text.winfo_toplevel())

    def render(self, blocks, invoice, busy):
        self.empty.pack_forget()
        self.pane.pack(fill='both', expand=True)
        self.resume_button.pack_forget()
        self.cancel_button.pack_forget()
        self.copy_button.pack_forget()
        self.diag_button.pack_forget()
        self.copy_button.configure(text='Copiar resultado')
        if not busy:
            self.diag_button.pack(side='right', padx=(8, 0))
            self.copy_button.pack(side='right')
            self.progress.stop()
            self.progress_bar_frame.pack_forget()
            self.progress_label.configure(text='')
            self._progress_running = False
            self._progress_mode = 'indeterminate'
        if busy:
            self.cancel_button.pack(side='right', padx=(0, 10))
            status_text = next((line for tag, line in blocks if tag != 'title' and isinstance(line, str)), '')
            import re
            pct_match = re.search(r'(\d{1,3})%', status_text)
            if not self._progress_running:
                self.progress.pack(side='left', fill='x', expand=True)
                self.progress_label.pack(side='right', padx=(8, 0))
                self.progress_bar_frame.pack(fill='x', pady=(10, 0), before=self.section_bar)
                self._progress_running = True
            if pct_match:
                pct = min(100, int(pct_match[1]))
                if self._progress_mode != 'determinate':
                    self.progress.stop()
                    self.progress.configure(mode='determinate', maximum=100)
                    self._progress_mode = 'determinate'
                self.progress['value'] = pct
                self.progress_label.configure(text=f'{pct}%')
            else:
                if self._progress_mode != 'indeterminate':
                    self.progress.configure(mode='indeterminate')
                    self.progress.start(12)
                    self._progress_mode = 'indeterminate'
                elif str(self.progress.cget('mode')) == 'indeterminate' and not self.progress['value']:
                    self.progress.start(12)
                self.progress_label.configure(text='')
        elif invoice:
            self.resume_button.pack(side='right', padx=(0, 10))
        if busy:
            if status_text.startswith('Atualizando o leitor'):
                section_title = 'Atualizando o leitor do Intersig…'
            elif status_text.startswith('Instalando o leitor'):
                section_title = 'Instalando o leitor do Intersig…'
            else:
                section_title = 'Consultando o Intersig…'
        else:
            section_title = 'Resultado da conferência'
        self.section.configure(text=section_title)
        self.detail.configure(text=invoice['supplier'] if invoice else 'Conferência de pedidos')
        self.text.configure(state='normal')
        self.text.delete('1.0', 'end')
        for tag, line in blocks:
            if tag == 'title':
                self.title.configure(text=line)
                continue
            if tag == 'heading' and self.text.compare('end-1c', '>', '1.0'):
                self.text.insert('end', '\n', 'gap')
            if line in ('Tudo certo.', 'Quantidades conferem.'):
                tag = 'success'
            elif line.startswith('Conferir modelo'):
                tag = 'warning'
            self.text.insert('end', line + '\n', tag)
        self.text.configure(state='disabled')
        self.text.yview_moveto(0)
