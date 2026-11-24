"""Render the code-native app mark at all installation sizes (Pillow)."""
from pathlib import Path
import math
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1] / 'app'
SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1024 1024">
  <defs>
    <linearGradient id="base" x2="1" y2="1"><stop stop-color="#182b50"/><stop offset="1" stop-color="#09152d"/></linearGradient>
    <radialGradient id="glow" cx="80%" cy="15%" r="90%"><stop stop-color="#386be1" stop-opacity=".30"/><stop offset="1" stop-color="#386be1" stop-opacity="0"/></radialGradient>
  </defs>
  <path fill="url(#base)" d="M0 0h1024v1024H0z"/>
  <path fill="url(#glow)" d="M0 0h1024v1024H0z"/>
  <path d="M265 660 410 505 535 585 735 360" fill="none" stroke="#f4f8ff" stroke-width="76" stroke-linecap="round" stroke-linejoin="round"/>
  <circle cx="735" cy="360" r="86" fill="#122447"/>
  <circle cx="735" cy="360" r="58" fill="#59e8c2"/>
</svg>
"""

def render():
    size = 1536
    image = Image.new('RGB', (size,size))
    pixels = image.load()
    for y in range(size):
        for x in range(size):
            u,v=x/(size-1),y/(size-1)
            t=(u+v)/2
            glow=max(0,1-math.hypot(u-.8,v-.15)/.9)*.3
            base=[24+(9-24)*t,43+(21-43)*t,80+(45-80)*t]
            pixels[x,y]=tuple(round(c*(1-glow)+g*glow) for c,g in zip(base,(56,107,225)))
    draw=ImageDraw.Draw(image)
    scale=size/1024
    points=[(round(x*scale),round(y*scale)) for x,y in [(265,660),(410,505),(535,585),(735,360)]]
    width=round(76*scale)
    draw.line(points,fill='#f4f8ff',width=width,joint='curve')
    for x,y in points:
        r=width/2
        draw.ellipse((x-r,y-r,x+r,y+r),fill='#f4f8ff')
    for radius,color in [(86,'#122447'),(58,'#59e8c2')]:
        x,y,r=735*scale,360*scale,radius*scale
        draw.ellipse((x-r,y-r,x+r,y+r),fill=color)
    return image

if __name__=='__main__':
    ROOT.joinpath('icon.svg').write_text(SVG,encoding='utf-8',newline='\n')
    image=render()
    for filename,size in [('apple-touch-icon-v2.png',180),('icon-192-v2.png',192),('icon-512-v2.png',512)]:
        image.resize((size,size),Image.Resampling.LANCZOS).save(ROOT/filename,optimize=True)
