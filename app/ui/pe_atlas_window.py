"""Bilingual, offline native P/E Atlas, shared by clinical and Korean CPX entry points."""
from __future__ import annotations

import json
import math
import time
import tkinter as tk
from tkinter import ttk

from app.analysis import pe_atlas
from app.ui import theme
from app.ui.widgets import ScrollableFrame
from app.ui.pe_atlas_renderer import AtlasRenderWorker, asset_path


class PeAtlasWindow:
    def __init__(self, parent, card_id=None, lang='en'):
        self.lang = lang
        self.initial_card_id = card_id
        self.cards = pe_atlas.load_cards()
        self.renderer = None
        self.animations = []
        self.win = tk.Toplevel(parent)
        self.win.title('신체진찰 아틀라스' if lang == 'ko' else 'P/E Atlas')
        self.win.geometry('1080x780')
        self.win.minsize(640, 480)
        self.win.protocol('WM_DELETE_WINDOW', self.close)
        self.win.bind('<Escape>', lambda e: self.back())
        self.win.bind('<Destroy>', lambda e: self._dispose() if e.widget is self.win else None)
        header = ttk.Frame(self.win)
        header.pack(fill=tk.X, padx=12, pady=10)
        self.back_button = ttk.Button(header, command=self.back)
        self.back_button.pack(side=tk.LEFT)
        self.title = ttk.Label(header, font=theme.font(13, 'bold'))
        self.title.pack(side=tk.LEFT, padx=12)
        for language, label in [('en','EN'), ('ko','한국어')]:
            ttk.Button(header, text=label, command=lambda l=language: self.set_language(l)).pack(side=tk.RIGHT)
        self.body = ttk.Frame(self.win)
        self.body.pack(fill=tk.BOTH, expand=True)
        self.card_id = card_id
        self.render()

    def _dispose(self):
        for animation in self.animations:
            animation.close()
        self.animations.clear()
        if self.renderer:
            self.renderer.close()
            self.renderer = None

    def close(self):
        self._dispose()
        self.win.destroy()

    def back(self):
        if self.card_id and not self.initial_card_id:
            self.card_id = None
            self.render()
        else:
            self.close()

    def set_language(self, lang):
        self.lang = lang
        self.render()

    def open_card(self, card_id):
        self.card_id = card_id
        self.render()

    def render(self):
        for a in self.animations:
            a.close()
        self.animations.clear()
        for child in self.body.winfo_children():
            child.destroy()
        ko = self.lang == 'ko'
        card = next((c for c in self.cards if c['id'] == self.card_id), None)
        self.title.config(text=pe_atlas.pick(card['name'], self.lang) if card else ('신체진찰 아틀라스' if ko else 'P/E Atlas'))
        self.back_button.config(text=('← 목록' if ko else '← List') if card and not self.initial_card_id else ('닫기' if ko else 'Close'))
        if not card:
            intro = ('검사 이름, 하는 법, 환자 안내, 양성·음성의 의미를 확인하세요. 그림은 실제 진찰 교육을 대신하지 않습니다.' if ko else
                     'Choose a technique to study its steps, patient phrases and interpretation. Simplified figures do not replace supervised practice.')
            ttk.Label(self.body, text=intro, wraplength=900).pack(fill=tk.X, padx=16, pady=8)
            search = tk.StringVar()
            ttk.Entry(self.body, textvariable=search).pack(fill=tk.X, padx=16, pady=6)
            listing = ttk.Treeview(self.body, columns=('purpose',), show='tree headings')
            listing.heading('#0', text='검사' if ko else 'Technique')
            listing.heading('purpose', text='목적' if ko else 'Purpose')
            listing.column('#0', width=300)
            listing.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(16,0), pady=6)
            scrollbar = ttk.Scrollbar(self.body, command=listing.yview)
            scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
            listing.config(yscrollcommand=scrollbar.set)
            def fill(*_):
                listing.delete(*listing.get_children())
                query = search.get().strip().casefold()
                for c in self.cards:
                    if query in json.dumps([c['name'],c.get('aka'),c['maneuver']], ensure_ascii=False).casefold():
                        listing.insert('', tk.END, iid=c['id'], text=pe_atlas.pick(c['name'],self.lang),
                                       values=(pe_atlas.pick(c['purpose'],self.lang),))
            search.trace_add('write', fill)
            fill()
            def selected(_):
                if listing.selection():
                    self.open_card(listing.selection()[0])
            listing.bind('<<TreeviewSelect>>', selected)
            return
        scroll = ScrollableFrame(self.body)
        scroll.pack(fill=tk.BOTH, expand=True)
        host = scroll.scrollable_frame
        def paragraph(text, bold=False):
            label = ttk.Label(host, text=text, wraplength=960, justify=tk.LEFT, font=theme.font(10, 'bold' if bold else 'normal'))
            label.pack(fill=tk.X, padx=20, pady=(8 if bold else 3,3))
            host.bind('<Configure>', lambda e, w=label: w.configure(wraplength=max(280,e.width-40)), add='+')
        if card.get('review',{}).get('status') != 'reviewed':
            paragraph('검수 전 초안입니다. 교과서·지도교수 설명과 함께 확인하세요.' if ko else
                      'Draft, not yet clinician-reviewed. Check the content against your textbook or tutor.')
        try:
            if self.renderer is None:
                self.renderer = AtlasRenderWorker()
            for diagram in ([True,False] if card.get('diagram') else [False]):
                if not card.get('diagram' if diagram else 'figure'):
                    continue
                if not diagram and card.get('diagram'):
                    paragraph('환자 자세' if ko else 'Patient position', True)
                a = AtlasAnimation(host, self.renderer, card, self.lang, diagram)
                a.pack(fill=tk.X, padx=16, pady=8)
                self.animations.append(a)
        except Exception as exc:
            paragraph(('그림을 불러오지 못했습니다: ' if ko else 'Could not load the figure: ') + str(exc))
        for key, en, korean in [('purpose','Why','왜 하나요'),('steps','How to do it','하는 법'),('say','What to say to the patient','환자 안내 (CPX)'),
                                ('positive','If positive','양성이면'),('negative','If negative','음성이면'),('evidence','Evidence','근거'),('pitfalls','Pitfalls','주의할 점')]:
            value = pe_atlas.pick(card.get(key),self.lang,[] if key in ('steps','say','pitfalls') else '')
            if value:
                paragraph(korean if ko else en, True)
                for i, line in enumerate(value if isinstance(value,list) else [value]):
                    paragraph((f'{i+1}. ' if key=='steps' else '• ' if key=='pitfalls' else '') + line)
        if card.get('sources'):
            paragraph('참고문헌' if ko else 'Sources', True)
            for source in card['sources']:
                paragraph(source)


class AtlasAnimation(ttk.Frame):
    def __init__(self, parent, renderer, card, lang, diagram=False):
        super().__init__(parent)
        self.renderer, self.card, self.lang, self.diagram = renderer, card, lang, diagram
        self.figure = card['diagram' if diagram else 'figure']
        self.playing, self.pinned, self.elapsed, self.last = True, None, 0, time.monotonic()
        self.after_id, self.dead, self.stable = None, False, False
        self.poll_id, self.future, self.pending = None, None, None
        self._last_frame_key = None
        view = self.figure.get('view',{})
        self.initial_camera = (view.get('elevation',0), view.get('azimuth',180 if self.figure.get('mirror') else 0))
        # JSON preset names are interpreted by the Kotlin renderer; reflect them
        # in the interactive camera as well.
        if view.get('preset') in ('top','oblique','side'):
            self.initial_camera = ({'top':90,'oblique':45,'side':0}[view['preset']], self.initial_camera[1])
        self.camera = self.initial_camera
        self.canvas = tk.Canvas(self, bg='#F7F4EE', height=360, highlightthickness=0)
        self.canvas.pack(fill=tk.X)
        self.caption = ttk.Label(self, wraplength=900, justify=tk.LEFT)
        self.caption.pack(fill=tk.X, pady=5)
        controls = ttk.Frame(self)
        controls.pack(fill=tk.X)
        self.play = ttk.Button(controls, text='Ⅱ', width=6, command=self.toggle)
        self.play.pack(side=tk.LEFT)
        for i in range(len(self.figure['frames'])):
            ttk.Button(controls, text=str(i+1), width=4, command=lambda n=i: self.pin(n)).pack(side=tk.LEFT, padx=2)
        if diagram:
            rules = json.loads(asset_path('notices.json').read_text(encoding='utf-8'))
            region = self.figure.get('region','')
            rule = next((r for r in rules if region in r['regions'] or r['prefix'] and region.startswith(r['prefix'])), rules[-1])
            ttk.Label(self, text=rule[lang], wraplength=900, justify=tk.LEFT).pack(fill=tk.X,pady=4)
        else:
            ttk.Label(self, text='그림을 끌어 회전하세요.' if lang=='ko' else 'Drag to rotate the figure.').pack(anchor='w',pady=4)
            for label, elevation in [('기본' if lang=='ko' else 'Card',None),('옆' if lang=='ko' else 'Side',0),('45°',45),('위' if lang=='ko' else 'Top',90)]:
                ttk.Button(controls, text=label, width=6, command=lambda e=elevation: self.preset(e)).pack(side=tk.RIGHT,padx=2)
            self.canvas.bind('<ButtonPress-1>', self.start_drag)
            self.canvas.bind('<B1-Motion>', self.drag)
        self.canvas.bind('<Configure>', lambda e: self.draw())
        self.tick()

    def close(self):
        self.dead = True
        if self.after_id:
            self.after_cancel(self.after_id)
            self.after_id = None
        if self.poll_id:
            self.after_cancel(self.poll_id)
            self.poll_id = None
        if self.future:
            self.future.cancel()

    def toggle(self):
        if self.pinned is not None:
            self.pinned = None
            self.playing = True
        else:
            self.playing = not self.playing
        self.last = time.monotonic()
        self.play.config(text='Ⅱ' if self.playing else '▶')
        self.draw()

    def pin(self, n):
        self.pinned = None if self.pinned == n else n
        self.draw()

    def preset(self, elevation):
        self.camera = self.initial_camera if elevation is None else (elevation,180 if math.cos(math.radians(self.initial_camera[1]))<0 else 0)
        self.stable = False
        self.draw()

    def start_drag(self, event):
        self.drag_start = (event.x,event.y)

    def drag(self, event):
        x,y = self.drag_start
        self.camera = pe_atlas.camera_drag(*self.camera,event.x-x,event.y-y,self.canvas.winfo_width(),self.canvas.winfo_height())
        self.drag_start = (event.x,event.y)
        self.stable = True
        self.draw()

    def tick(self):
        if self.dead:
            return
        now = time.monotonic()
        if self.playing and self.pinned is None:
            self.elapsed += (now-self.last)*1000
            self.draw()
        self.last = now
        self.after_id = self.after(66,self.tick)

    def draw(self):
        if self.dead or self.canvas.winfo_width()<2:
            return
        p = self.pinned if self.pinned is not None else pe_atlas.position(self.figure,self.elapsed)
        width = min(1000,max(300,self.canvas.winfo_width()))
        key = (p,self.lang,*self.camera,self.diagram,self.stable,width)
        if key == self._last_frame_key:
            return
        self.pending = key
        if self.future is None:
            self._submit_frame()

    def _submit_frame(self):
        key,self.pending = self.pending,None
        self._render_key = key
        self.future = self.renderer.submit(self.card,*key)
        self.poll_id = self.after(20,self._poll_frame)

    def _poll_frame(self):
        self.poll_id = None
        if self.dead:
            return
        if not self.future.done():
            self.poll_id = self.after(20,self._poll_frame)
            return
        from PIL import ImageTk
        try:
            image = self.future.result()
            self.photo = ImageTk.PhotoImage(image)
            self.canvas.config(height=self.photo.height())
            self.canvas.delete('all')
            self.canvas.create_image(self.canvas.winfo_width()/2,0,image=self.photo,anchor='n')
            p = self._render_key[0]
            self.caption.config(text=pe_atlas.pick(self.figure['frames'][int(p)%len(self.figure['frames'])].get('caption'),self.lang))
            self._last_frame_key = self._render_key
        except Exception as exc:
            self.caption.config(text=('그림 오류: ' if self.lang=='ko' else 'Figure error: ')+str(exc))
            self.playing = False
            self.pending = None
        self.future = None
        if self.pending is not None:
            self._submit_frame()


def atlas_links(parent, maneuvers, lang='en'):
    """Snapshot-owned maneuver links; never reads a previous global session."""
    cards = pe_atlas.for_maneuvers(pe_atlas.load_cards(),maneuvers)
    for card in cards:
        text = ('검사 보기' if lang=='ko' else 'View this exam')+' · '+pe_atlas.pick(card['name'],lang)
        ttk.Button(parent,text=text,command=lambda c=card: PeAtlasWindow(parent,c['id'],lang)).pack(fill=tk.X,pady=2)
