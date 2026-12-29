import struct,json,re
p="/opt/OpenBot/app/resources/app.asar"
f=open(p,"rb"); hdr=f.read(16)
sz1,sz2=struct.unpack("<II",hdr[4:12])
js=f.read(sz2).decode("utf-8")
h=json.loads(js)
print("top keys:", list(h.get("files",{}).keys()))
def find(node,target,prefix=""):
    for k,v in node.get("files",{}).items():
        p2=f"{prefix}/{k}"
        if k==target: print("FOUND",target,p2)
        if "files" in v: find(v,target,p2)
find(h,"teamWebrtc.cjs")
find(h,"index.cjs")
data=open(p,"rb").read()
for m in list(re.finditer(re.escape(b"openbot-app://app"),data))[:10]:
    i=m.start()
    s=data[max(0,i-200):i+200].decode("utf-8",errors="replace")
    if "loadURL" in s or "index.html" in s: print("URLCTX:",s)
