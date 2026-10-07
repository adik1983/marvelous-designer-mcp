import struct,re,sys
lines=open('clocscene_dis.txt').read().split('\n')
data=open('clocscene_arm64.dylib','rb').read()
DC_VA=0x45dc000; DC_OFF=73252864
VT={'Pattern':0x46fdb38+0x10,'Utility':0x46fe440+0x10,'Export':0x46fcc50+0x10,'Fabric':0x46fd068+0x10,'Import':0x46fd990+0x10}
def slot(vt,off):
    v=struct.unpack_from('<Q',data,DC_OFF+vt+off-DC_VA)[0]; return v & 0xFFFFFFFFF
idx={}
for i,l in enumerate(lines):
    m=re.search(r'literal pool for: "\[Python\] (\w+) "',l)
    if m: idx.setdefault(m.group(1),[]).append(i)
addr_line={}
for i,l in enumerate(lines):
    if re.match(r'^[0-9a-f]{16}\t',l): addr_line[int(l[:16],16)]=i
def body(a,n=4):
    i=addr_line.get(a)
    if i is None: return '?'
    return ' | '.join(x.split('\t',1)[1].split(' ;')[0] for x in lines[i:i+n] if '\t' in x)
for name in sys.argv[1:]:
    res=[]
    for i in idx.get(name,[]):
        api=None
        for j in range(i,i+80):
            m=re.search(r'APICommand(\d+)Get(\w+?)APIEv',lines[j])
            if m: api=m.group(2); start=j; break
        if not api: continue
        for j in range(start,start+40):
            m=re.search(r'ldr\s+(x\d+), \[(x\d+), #0x([0-9a-f]+)\]',lines[j])
            if m and any(('blr\t'+m.group(1)) in lines[k] for k in range(j+1,j+10)):
                off=int(m.group(3),16); t=slot(VT[api],off)
                res.append(f'{api} slot {hex(off)} -> {hex(t)} :: {body(t)[:110]}'); break
    print(name, '=>', res if res else 'not resolved')
