"""Extract one upright page image per PDF page (orientation verified from contact sheets)."""
import fitz, io, os, glob, json
from PIL import Image

pdfs = sorted(glob.glob('downloads/*.pdf'))
# rotate(+90) CCW where True
RULES = {0: lambda p: p <= 10, 1: lambda p: False, 2: lambda p: True}
OUT = 'pages'
os.makedirs(OUT, exist_ok=True)
manifest = []
for vi, pdf in enumerate(pdfs):
    d = fitz.open(pdf)
    vol = 'v%d' % (vi + 1)
    os.makedirs(os.path.join(OUT, vol), exist_ok=True)
    nrot = 0
    for i in range(len(d)):
        pno = i + 1
        need_rot = RULES[vi](pno)
        infos = d[i].get_image_info(xrefs=True)
        dst = os.path.join(OUT, vol, '%s_p%04d.jpg' % (vol, pno))
        if len(infos) == 1 and not need_rot:
            open(dst, 'wb').write(d.extract_image(infos[0]['xref'])['image'])
        elif len(infos) == 1:
            im = Image.open(io.BytesIO(d.extract_image(infos[0]['xref'])['image']))
            im.rotate(90, expand=True).save(dst, 'JPEG', quality=95, subsampling=0)
            nrot += 1
        else:
            pix = d[i].get_pixmap(dpi=300)
            im = Image.frombytes('RGB', (pix.width, pix.height), pix.samples)
            if need_rot:
                im = im.rotate(90, expand=True); nrot += 1
            im.save(dst, 'JPEG', quality=95, subsampling=0)
        manifest.append({'vol': vol, 'page': pno, 'file': dst.replace(os.sep, '/'),
                         'rotated': need_rot, 'imgs': len(infos),
                         'src': os.path.basename(pdf)})
    print('%s: %d pages, %d rotated  <- %s' % (vol, len(d), nrot, os.path.basename(pdf)[:45]))
    d.close()
with open('pages/manifest.json', 'w', encoding='utf-8') as f:
    json.dump(manifest, f, ensure_ascii=False, indent=1)
print('total', len(manifest), 'images')
