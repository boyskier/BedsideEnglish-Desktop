"""Run the original Kotlin geometry in embedded V8; paint locally with Pillow.

The tiny Canvas recorder captures drawAtlas calls in their original painter's
order. No browser, server, network or Node runtime is used by the application.
"""
from __future__ import annotations

import json
import math
import os
import re
import sys
from functools import lru_cache
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor


def asset_path(name):
    base = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[2]))
    return base / 'app' / 'assets' / 'pe-atlas' / name


_RECORDER = r"""
function nativeFrame(text,p,lang,elevation,azimuth,diagram,stable) {
  const commands=[]; let path=[];
  const g={fillStyle:'',strokeStyle:'',lineWidth:1,font:'',
    setTransform(){},translate(){},scale(){},fillRect(){},
    beginPath(){path=[]},moveTo(x,y){path.push([x,y])},lineTo(x,y){path.push([x,y])},closePath(){},
    fill(){commands.push(['poly',g.fillStyle,path])},
    stroke(){commands.push(['stroke',g.strokeStyle,path,g.lineWidth])},
    arc(x,y,r){commands.push(['ellipse',g.fillStyle,x,y,r,r,0])},
    ellipse(x,y,rx,ry,rot){commands.push(['ellipse',g.fillStyle,x,y,rx,ry,rot])},
    strokeText(){},fillText(text,x,y){commands.push(['text',g.fillStyle,x,y,text,g.font])}
  };
  // ellipse/arc already recorded their fill, so don't add an empty polygon.
  const fill=g.fill; g.fill=()=>{if(path.length)fill()};
  PeAtlasNative.drawAtlas({width:480,getContext(){return g}},text,p,lang,elevation,azimuth,diagram,1,stable);
  return JSON.stringify(commands);
}
"""


class AtlasRenderer:
    def __init__(self):
        from py_mini_racer import MiniRacer
        self._js = MiniRacer()
        self._js.eval(asset_path('renderer.js').read_text(encoding='utf-8'))
        self._js.eval(_RECORDER)

    def commands(self, card, progress=0, lang='en', elevation=0, azimuth=0,
                 diagram=False, stable=False):
        args = [json.dumps(card, ensure_ascii=False), float(progress), lang,
                float(elevation), float(azimuth), bool(diagram), bool(stable)]
        return json.loads(self._js.eval('nativeFrame(...' + json.dumps(args) + ')'))

    def close(self):
        self._js.close()

    def image(self, card, progress=0, lang='en', elevation=0, azimuth=0,
              diagram=False, stable=False, width=720):
        from PIL import Image, ImageDraw
        # Supersampling preserves the fine contact/force lines on native Tk.
        scale = max(1, width / 480) * 1.5
        image = Image.new('RGB', (round(480 * scale), round(270 * scale)), '#F7F4EE')
        draw = ImageDraw.Draw(image, 'RGBA')
        def points(values):
            return [(x * scale, y * scale) for x, y in values]
        for command in self.commands(card, progress, lang, elevation, azimuth, diagram, stable):
            kind, color, *values = command
            rgba = re.fullmatch(r'rgba\((\d+),(\d+),(\d+),([\d.]+)\)', color)
            ink = tuple(map(int, rgba.groups()[:3])) + (round(float(rgba[4]) * 255),)
            if kind == 'poly' and len(values[0]) >= 3:
                draw.polygon(points(values[0]), fill=ink)
            elif kind == 'stroke' and values[0]:
                pts = points(values[0])
                stroke_width = max(1, round(values[1] * scale))
                draw.line(pts, fill=ink, width=stroke_width, joint='curve')
                r = stroke_width / 2
                for x, y in (pts[0], pts[-1]):
                    draw.ellipse((x-r, y-r, x+r, y+r), fill=ink)
            elif kind == 'ellipse':
                x, y, rx, ry, rotation = values
                cr, sr = math.cos(rotation), math.sin(rotation)
                pts = [(x + rx*math.cos(t)*cr - ry*math.sin(t)*sr,
                        y + rx*math.cos(t)*sr + ry*math.sin(t)*cr)
                       for t in (i * math.tau / 64 for i in range(64))]
                draw.polygon(points(pts), fill=ink)
            elif kind == 'text':
                x, y, text, font = values
                size = float(re.search(r'([\d.]+)px', font)[1])
                draw.text((x*scale, y*scale), text, font=_font(round(size*scale), 'bold' in font),
                          fill=ink, anchor='mm', stroke_width=max(1, round(1.5*scale)),
                          stroke_fill=(247,244,238,219))
        return image.resize((width, round(width * 270 / 480)), Image.Resampling.LANCZOS)


class AtlasRenderWorker:
    """A single renderer thread; Tk only polls futures, never paints off-thread."""
    def __init__(self):
        self.executor = ThreadPoolExecutor(max_workers=1,thread_name_prefix='pe-atlas')
        self.renderer = None

    def submit(self, *args):
        def render():
            if self.renderer is None:
                self.renderer = AtlasRenderer()
            return self.renderer.image(*args)
        return self.executor.submit(render)

    def close(self):
        def dispose():
            if self.renderer:
                self.renderer.close()
                self.renderer = None
        self.executor.submit(dispose)
        self.executor.shutdown(wait=False)


@lru_cache(maxsize=128)
def _font(size, bold):
    from PIL import ImageFont
    names = [Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts' / ('malgunbd.ttf' if bold else 'malgun.ttf'),
             Path('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf')]
    for name in names:
        if name.exists():
            return ImageFont.truetype(str(name), max(1, size))
    return ImageFont.load_default()
