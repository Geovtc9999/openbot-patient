import json
import os
import shutil
import struct

ASAR = '/opt/OpenBot/app/resources/app.asar'
UNPACKED = '/opt/OpenBot/app/resources/app.asar.unpacked'
DEST = '/data/app-extracted'

with open(ASAR, 'rb') as f:
    head = f.read(16)
    pickle_total = struct.unpack('<I', head[4:8])[0]
    js_len = struct.unpack('<I', head[12:16])[0]
    f.seek(16)
    header = json.loads(f.read(js_len).decode('utf-8'))
    data_start = 8 + pickle_total
    # sanity check on package.json before extracting anything
    pkg_entry = header['files']['package.json']
    f.seek(data_start + int(pkg_entry['offset']))
    pkg_raw = f.read(pkg_entry['size'])
    json.loads(pkg_raw.decode('utf-8'))
    print('header verified, data_start=', data_start)


def walk(node, prefix=''):
    out = []
    for name, entry in node.get('files', {}).items():
        p = f'{prefix}/{name}' if prefix else name
        if 'files' in entry:
            out.extend(walk(entry, p))
        else:
            out.append((p, entry))
    return out


if os.path.exists(DEST):
    shutil.rmtree(DEST)
os.makedirs(DEST, exist_ok=True)

with open(ASAR, 'rb') as f:
    for rel, entry in walk(header):
        dst = os.path.join(DEST, rel)
        if 'link' in entry:
            continue
        if entry.get('unpacked'):
            continue
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        off = data_start + int(entry['offset'])
        f.seek(off)
        remaining = entry['size']
        with open(dst, 'wb') as out:
            while remaining > 0:
                chunk = f.read(min(4 * 1024 * 1024, remaining))
                if not chunk:
                    raise RuntimeError('EOF reading ' + rel)
                out.write(chunk)
                remaining -= len(chunk)
        if entry.get('executable'):
            os.chmod(dst, 0o755)

# overlay unpacked files
count = 0
if os.path.isdir(UNPACKED):
    for root, dirs, files in os.walk(UNPACKED):
        rel_root = os.path.relpath(root, UNPACKED)
        for fn in files:
            src = os.path.join(root, fn)
            rel = fn if rel_root == '.' else f'{rel_root}/{fn}'
            dst = os.path.join(DEST, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            if os.path.exists(dst):
                os.remove(dst)
            shutil.copy2(src, dst)
            count += 1

# recreate symlinks from asar link entries
links = 0
for rel, entry in walk(header):
    if 'link' in entry:
        dst = os.path.join(DEST, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        if not os.path.lexists(dst):
            target = entry['link']
            # asar link is path relative to asar root
            if not os.path.exists(os.path.join(DEST, target)):
                target = os.path.join(os.path.relpath(os.path.join(DEST, os.path.dirname(entry['link'])), os.path.dirname(dst)), entry['link'])
            os.symlink(entry['link'] if not target.startswith('/') else target, dst)
            links += 1

pkg_path = os.path.join(DEST, 'package.json')
pkg = json.load(open(pkg_path))
main_rel = pkg['main']
print('extracted files ok, unpacked copied:', count, 'links:', links, 'main:', main_rel)
print('main exists:', os.path.exists(os.path.join(DEST, main_rel)))
bootstrap = (
    "try { require('node:inspector').open(9230, '127.0.0.1'); } catch (e) { console.error('inspector open failed', e); }\n"
    f"require('./{main_rel}');\n"
)
open(os.path.join(DEST, 'bootstrap.cjs'), 'w').write(bootstrap)
pkg['main'] = 'bootstrap.cjs'
json.dump(pkg, open(pkg_path, 'w'), indent=2)
print('bootstrap ready')
