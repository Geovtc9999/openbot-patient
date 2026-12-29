import copy
import hashlib
import json
import struct

SRC = '/d/app-patched.asar'
OUT = '/d/app-patched-new.asar'

with open(SRC, 'rb') as f:
    head = f.read(16)
    pt = struct.unpack('<I', head[4:8])[0]
    jl = struct.unpack('<I', head[12:16])[0]
    f.seek(16)
    hdr = json.loads(f.read(jl).decode('utf-8'))
    data_start = 8 + pt

import os
orig_data_size = os.path.getsize(SRC) - data_start

pkg_entry = hdr['files']['package.json']
with open(SRC, 'rb') as f:
    f.seek(data_start + int(pkg_entry['offset']))
    orig_pkg_bytes = f.read(pkg_entry['size'])
pkg = json.loads(orig_pkg_bytes.decode('utf-8'))
pkg['main'] = './out/main/bootstrap.mjs'
new_pkg_bytes = json.dumps(pkg, separators=(',', ':')).encode('utf-8')
assert len(new_pkg_bytes) <= pkg_entry['size'], (len(new_pkg_bytes), pkg_entry['size'])
new_pkg_bytes = new_pkg_bytes + b' ' * (pkg_entry['size'] - len(new_pkg_bytes))

code = (
    "import('node:inspector').then(m=>m.open(9230,'127.0.0.1')).catch(e=>process.stderr.write('inspector-err:'+e.message));"
    "\nawait import('./start.js');\n"
).encode('utf-8')

h2 = copy.deepcopy(hdr)
sha = hashlib.sha256(code).hexdigest()
block = 4194304
blocks = [hashlib.sha256(code[i:i+block]).hexdigest() for i in range(0, len(code), block)]
h2['files']['out']['files']['main']['files']['bootstrap.mjs'] = {
    'size': len(code),
    'offset': str(orig_data_size),
    'integrity': {'algorithm': 'SHA256', 'hash': sha, 'blockSize': block, 'blocks': blocks},
}

js_bytes = json.dumps(h2, separators=(',', ':')).encode('utf-8')
L = len(js_bytes)
L_al = (L + 3) & ~3
new_hdr_block = struct.pack('<4I', 4, 8 + L_al, 4 + L_al, L) + js_bytes + b'\x00' * (L_al - L)
new_data_start = len(new_hdr_block)

with open(SRC, 'rb') as fin, open(OUT, 'wb') as fout:
    fin.seek(data_start)
    remaining = orig_data_size
    while remaining > 0:
        chunk = fin.read(min(8 * 1024 * 1024, remaining))
        fout.write(chunk)
        remaining -= len(chunk)
    fout.write(code)

# prepend new header block
with open(OUT, 'rb') as f:
    body = f.read()
with open(OUT, 'wb') as f:
    f.write(new_hdr_block + body)

# patch package.json bytes at new offset in place
with open(OUT, 'r+b') as f:
    f.seek(new_data_start + int(pkg_entry['offset']))
    f.write(new_pkg_bytes)

# verify
with open(OUT, 'rb') as f:
    f.seek(new_data_start + int(pkg_entry['offset']))
    assert json.loads(f.read(pkg_entry['size']))['main'] == './out/main/bootstrap.mjs'
    f.seek(new_data_start + int(h2['files']['out']['files']['main']['files']['bootstrap.mjs']['offset']))
    assert f.read(len(code)) == code

os.replace(OUT, SRC)
print('asar rebuilt with bootstrap OK, new header size:', len(new_hdr_block))
