#!/usr/bin/env python3
"""Rebuild the rekskemma Fjord brand kit from editable SVG geometry.
Requires Python 3, Inkscape, Pillow, and fontTools. Inter Bold is only used to
regenerate the original outlined wordmark; no font needs to be installed to
use the already-generated vector assets. Set INTER_BOLD to its local path.
"""
from pathlib import Path
import os, subprocess, json, html, math
from fontTools.ttLib import TTFont
from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.boundsPen import BoundsPen
from PIL import Image
R=Path(__file__).resolve().parents[1]
NAVY='#132F43'; COPPER='#B76A42'; PARCHMENT='#F8F5EF'; INK='#132F43'; WHITE='#FFFFFF'
NIGHT='#0D202F'; LIGHT_HULL='#E8F0F4'; LIGHT_COPPER='#E5A57D'; STEEL='#496273'; BORDER='#D4DCE0'; MUTED='#50636F'
HULL='''M 200,175 C 143,175 108,175 81,164 C 56,154 53,135 60,116 C 65,102 74,88 74,75 C 74,59 63,49 48,49 C 32,49 20,60 20,73 C 20,86 32,92 42,85 C 33,85 29,77 33,70 C 37,63 47,62 54,68 C 63,76 54,89 46,101 C 31,124 15,144 16,170 C 16,198 28,222 55,239 C 88,260 139,265 200,265 C 261,265 312,260 345,239 C 372,222 384,198 384,170 C 385,144 369,124 354,101 C 346,89 337,76 346,68 C 353,62 363,63 367,70 C 371,77 367,85 358,85 C 368,92 380,86 380,73 C 380,60 368,49 352,49 C 337,49 326,59 326,75 C 326,88 335,102 340,116 C 347,135 344,154 319,164 C 292,175 257,175 200,175 Z M 40,158 C 52,188 108,205 200,205 C 292,205 348,188 360,158 C 360,194 310,217 200,217 C 90,217 40,194 40,158 Z'''
# Native SVG holes, not white overlays. True transparency on arbitrary backgrounds.
def crate(x,y,w,h,fill,micro=False):
    if micro: return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="1" fill="{fill}"/>'
    # Four triangles with a controlled diagonal gap and square external outline.
    cx=x+w/2; cy=y+h/2; g=5.5
    pts=[[(x+g,y),(x+w-g,y),(cx,cy-g*0.78)],[(x+w,y+g),(x+w,y+h-g),(cx+g*1.4,cy)],[(x+w-g,y+h),(x+g,y+h),(cx,cy+g*.78)],[(x,y+h-g),(x,y+g),(cx-g*1.4,cy)]]
    return ''.join(f'<polygon fill="{fill}" points="'+' '.join(f'{a:g},{b:g}' for a,b in p)+'"/>' for p in pts)
def mark(hull=NAVY,cargo=COPPER,micro=False):
    return f'<path d="{HULL}" fill="{hull}" fill-rule="evenodd"/>'+crate(146,14,108,70,cargo,micro)+crate(90,91,106,70,cargo,micro)+crate(204,91,106,70,cargo,micro)
font_path=Path(os.environ.get('INTER_BOLD','/usr/share/fonts/truetype/artifacts/inter/Inter_700Bold.ttf'))
f=TTFont(font_path); glyphs=f.getGlyphSet(); cm=f.getBestCmap(); hmtx=f['hmtx'].metrics
letters='rekskemma'; tracking=-23; adv=0; pieces=[]; minx=1e8; maxx=-1e8; miny=1e8; maxy=-1e8
for ch in letters:
    name=cm[ord(ch)]; g=glyphs[name]; pen=SVGPathPen(glyphs); g.draw(pen); b=BoundsPen(glyphs); g.draw(b); x0,y0,x1,y1=b.bounds; minx=min(minx,adv+x0);maxx=max(maxx,adv+x1); miny=min(miny,y0);maxy=max(maxy,y1)
    pieces.append(f'<path transform="translate({adv} 0)" d="{pen.getCommands()}"/>');adv+=hmtx[name][0]+tracking
WORD=''.join(pieces); WW=maxx-minx; WH=maxy-miny

def wordmark(x,y,w,color=NAVY):
    s=w/WW
    return f'<g fill="{color}" transform="translate({x:.5f} {y:.5f}) scale({s:.8f} {-s:.8f}) translate({-minx} {-maxy})">{WORD}</g>'
def place_mark(x,y,w,hull=NAVY,cargo=COPPER,micro=False): return f'<g transform="translate({x} {y}) scale({w/400})">{mark(hull,cargo,micro)}</g>'
def svg(w,h,body,title='rekskemma',desc='Norse cargo ship carrying three stacked crates.'):
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="img" aria-label="{html.escape(title)}"><title>{html.escape(title)}</title><desc>{html.escape(desc)}</desc>{body}</svg>\n'
def write(rel,data):
    p=R/rel;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(data);return p

def render(src,dest,width=None,height=None):
    p=R/dest;p.parent.mkdir(parents=True,exist_ok=True)
    cmd=['inkscape',str(src),'--export-type=png','--export-filename='+str(p)]
    if width: cmd+=['--export-width='+str(width)]
    if height:cmd+=['--export-height='+str(height)]
    subprocess.run(cmd,check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL);return p

def variant(suffix,h,c,t):
    v=write(f'logos/rekskemma-stacked-{suffix}.svg',svg(440,360,place_mark(20,10,400,h,c)+wordmark(18,290,404,t),f'rekskemma — {suffix} stacked'))
    render(v,f'logos/rekskemma-stacked-{suffix}.png',880)
    v=write(f'logos/rekskemma-horizontal-{suffix}.svg',svg(800,220,place_mark(18,10,285,h,c)+wordmark(326,84,450,t),f'rekskemma — {suffix} horizontal'))
    render(v,f'logos/rekskemma-horizontal-{suffix}.png',1600)
    v=write(f'logos/rekskemma-mark-{suffix}.svg',svg(400,280,mark(h,c),f'rekskemma — {suffix} symbol'))
    render(v,f'logos/rekskemma-mark-{suffix}.png',800)
    v=write(f'logos/rekskemma-wordmark-{suffix}.svg',svg(440,88,wordmark(10,11,420,t),f'rekskemma — {suffix} wordmark'))
for s,h,c,t in [('fjord',NAVY,COPPER,NAVY),('dark',LIGHT_HULL,LIGHT_COPPER,LIGHT_HULL),('mono-navy',NAVY,NAVY,NAVY),('mono-white',WHITE,WHITE,WHITE)]:variant(s,h,c,t)
# Square tile with mark optically centered. Larger tile versions use detailed crate braces.
def tile(w=512,maskable=False,micro=False,rounded=False):
    k=0.70 if maskable else 0.85
    sz=w*k; x=(w-sz)/2; y=(w-sz*0.68)/2
    bg=f'<rect width="{w}" height="{w}"'+(f' rx="{w*.19}"' if rounded else '')+f' fill="{NAVY}"/>'
    return svg(w,w,bg+place_mark(x,y,sz,LIGHT_HULL,LIGHT_COPPER,micro),'rekskemma application icon')
normal=write('web/icons/app-icon.svg',tile(512,rounded=True)); mask=write('web/icons/maskable-icon.svg',tile(512,maskable=True)); micro=write('web/icons/favicon.svg',tile(64,micro=True,rounded=True))
for px in [16,32,48,64,96,128,192,256,512]:
    render(micro if px<=48 else normal,f'web/icons/icon-{px}.png',px,px)
for px in [192,512]:render(mask,f'web/icons/maskable-{px}.png',px,px)
# Apple rounds its own icon; an opaque square avoids unexpected edge rendering.
apple=write('source/apple-touch-source.svg',tile(512)); render(apple,'web/icons/apple-touch-icon.png',180,180)
# Multi-resolution ICO with purpose-built smaller icon geometry.
ims=[Image.open(R/f'web/icons/icon-{x}.png').convert('RGBA') for x in (16,32,48)]
ims[-1].save(R/'web/icons/favicon.ico',sizes=[(16,16),(32,32),(48,48)],append_images=ims[:-1])
# Single-color Safari pinned-tab shape, transparent background; normalized square.
write('web/icons/safari-pinned-tab.svg',svg(100,100,place_mark(5,18,90,'#000000','#000000',True),'rekskemma pinned tab'))
# GitHub images. Avatar intentionally has an opaque square background.
av=write('github/avatar.svg',tile(512));render(av,'github/avatar.png',512,512)
# GitHub social image + matching source; no unverified repo URL or claims.
preview=svg(1280,640,f'<rect width="1280" height="640" fill="{NIGHT}"/><rect x="38" y="38" width="1204" height="564" rx="24" fill="none" stroke="{STEEL}" stroke-width="2"/>'+place_mark(72,114,490,LIGHT_HULL,LIGHT_COPPER)+wordmark(590,224,610,LIGHT_HULL)+f'<text x="590" y="375" fill="{LIGHT_COPPER}" font-family="Inter, sans-serif" font-size="34" font-weight="400">Inventory management</text>', 'rekskemma GitHub social preview')
sv=write('github/social-preview.svg',preview);render(sv,'github/social-preview.png',1280,640)
for suf in ['fjord','dark']:
    src=R/f'logos/rekskemma-horizontal-{suf}.svg'; (R/f'github/readme-{suf}.svg').write_bytes(src.read_bytes());render(src,f'github/readme-{suf}.png',1200)
# Brand board: reviewable static vector, rendered as PNG so it can be shared easily.
def tx(x,y,s,size=25,color=NAVY,weight=400):return f'<text x="{x}" y="{y}" font-family="Inter, sans-serif" font-size="{size}" font-weight="{weight}" fill="{color}">{html.escape(s)}</text>'
board=f'<rect width="1600" height="1080" fill="{PARCHMENT}"/>'+tx(60,76,'rekskemma',36,NAVY,700)+tx(61,112,'FJORD / BRAND IDENTITY',18,MUTED,700)
board+='<rect x="60" y="148" width="940" height="494" rx="16" fill="#FFFFFF"/>'+place_mark(310,176,440)+wordmark(290,481,480)+tx(90,610,'Primary logo · light surfaces',22,MUTED)
board+=f'<rect x="1024" y="148" width="516" height="494" rx="16" fill="{NIGHT}"/>'+place_mark(1093,190,378,LIGHT_HULL,LIGHT_COPPER)+wordmark(1090,476,384,LIGHT_HULL)+tx(1054,610,'Dark-surface lockup',22,LIGHT_HULL)
board+=tx(60,697,'Core colors',28,NAVY,700)
cols=[('Fjord',NAVY,WHITE),('Copper',COPPER,'#111111'),('Parchment',PARCHMENT,NAVY),('Night',NIGHT,WHITE),('Sea mist',LIGHT_HULL,NAVY),('Copper light',LIGHT_COPPER,NAVY)]
for i,(nm,c,fg) in enumerate(cols):
    x=60+i*249; board+=f'<rect x="{x}" y="723" width="233" height="110" rx="12" fill="{c}" stroke="{BORDER}" stroke-width="1"/>'+tx(x+15,763,nm,22,fg,700)+tx(x+15,806,c,20,fg)
board+=tx(60,893,'App icon and typography',28,NAVY,700)
board+=f'<rect x="60" y="918" width="132" height="132" rx="24" fill="{NAVY}"/>'+place_mark(70,941,112,LIGHT_HULL,LIGHT_COPPER)+wordmark(229,935,352)+tx(230,1029,'Inter · bold wordmark / regular UI text',22,MUTED)
for i,s in enumerate([48,32,16]):
    x=[960,1060,1140][i]; board+=f'<rect x="{x}" y="972" width="{s}" height="{s}" rx="{s*.19}" fill="{NAVY}"/>'+place_mark(x+s*.075,972+s*.21,s*.85,LIGHT_HULL,LIGHT_COPPER,True)+tx(x,1050,f'{s}px',17,MUTED)
board+=tx(1300,1040,'v1.0',22,MUTED)
bs=write('brand/brand-board.svg',svg(1600,1080,board,'rekskemma Fjord brand board'));render(bs,'brand/brand-board.png',1600,1080)
# Sanity-check contrast ratios for stated role colors.
def luminance(hex):
    a=[int(hex[i:i+2],16)/255 for i in (1,3,5)];return sum(x*y for x,y in zip([v/12.92 if v<=.04045 else ((v+.055)/1.055)**2.4 for v in a],[.2126,.7152,.0722]))
def contrast(a,b):
    a,b=sorted((luminance(a),luminance(b)));return (b+.05)/(a+.05)
for a,b in [(NAVY,PARCHMENT),(WHITE,NAVY),(COPPER,WHITE),(NIGHT,LIGHT_HULL),(LIGHT_COPPER,NIGHT),(MUTED,PARCHMENT)]: print(a,b,round(contrast(a,b),2))
