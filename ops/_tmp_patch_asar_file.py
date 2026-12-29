import json
import struct

P = '/d/app-patched.asar'
with open(P, 'rb') as f:
    head = f.read(16)
    pt = struct.unpack('<I', head[4:8])[0]
    jl = struct.unpack('<I', head[12:16])[0]
    f.seek(16)
    hdr = json.loads(f.read(jl).decode())
    ds = 8 + pt


def get_path(files, path):
    parts = path.split('/')
    node = files
    for i, part in enumerate(parts):
        entry = node[part]
        if i < len(parts) - 1:
            node = entry['files']
        else:
            return entry
    return None


cur = get_path(hdr['files'], 'out/main/start.js')
off = ds + int(cur['offset'])
size = cur['size']
with open(P, 'rb') as f:
    f.seek(off)
    original = f.read(size).decode('utf-8')
assert '// src/main/start.ts' in original, original[:120]

prefix = "import('node:inspector').then(m=>m.open(9230,'127.0.0.1')).catch(e=>process.stderr.write('inspector-err:'+e.message+'\\n'));\\n"
# prefix currently contains literal \n escapes? Build real newline cleanly:
prefix = "import('node:inspector').then(m=>m.open(9230,'127.0.0.1')).catch(e=>process.stderr.write('inspector-err:'+e.message));" + chr(10)
new_bytes = (prefix + original).encode('utf-8')
assert len(new_bytes) <= size, (len(new_bytes), size)
new_bytes = new_bytes + b' ' * (size - len(new_bytes))

with open(P, 'r+b') as f:
    f.seek(off)
    f.write(new_bytes)

# verify readback
with open(P, 'rb') as f:
    f.seek(off)
    back = f.read(size)
assert back == new_bytes
print('patched asar entry OK at offset', off, 'len', size)
