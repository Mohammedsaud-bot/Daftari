"""Put the website's current files (books/, index.html, sw.js, ...) into the ALC Library APK.

Usage: python3 tool/patch_alc_apk.py tool/alc_base.apk out-unsigned.apk
The old signature is dropped; the workflow then zipaligns and signs the result.
"""
import os, sys, zipfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
SITE = ['books', 'icons', 'index.html', 'manifest.json', 'sw.js']
src, dst = sys.argv[1], sys.argv[2]


def site_file(name):
    rel = name[len('assets/public/'):]
    if not name.startswith('assets/public/') or rel.split('/')[0] not in SITE:
        return None
    p = os.path.join(ROOT, rel)
    return p if os.path.isfile(p) else None


replaced = 0
with zipfile.ZipFile(src) as zin, zipfile.ZipFile(dst, 'w') as zout:
    for info in zin.infolist():
        n = info.filename
        if n.startswith('META-INF/') and (n.endswith(('.SF', '.RSA', '.DSA', '.EC')) or n == 'META-INF/MANIFEST.MF'):
            continue
        p = site_file(n)
        data = open(p, 'rb').read() if p else zin.read(n)
        replaced += bool(p)
        zi = zipfile.ZipInfo(n, date_time=info.date_time)
        zi.compress_type = info.compress_type
        zi.external_attr = info.external_attr
        zout.writestr(zi, data)
print(f'replaced {replaced} files from the website')
