import struct,re,sys,json
lines=open('clocscene_dis.txt').read().split('\n')
data=open('clocscene_arm64.dylib','rb').read()
DC_VA=0x45dc000; DC_OFF=73252864
VT={'Pattern':0x46fdb38+0x10,'Utility':0x46fe440+0x10,'Export':0x46fcc50+0x10,'Fabric':0x46fd068+0x10,'Import':0x46fd990+0x10}
def slot(vt,off):
    v=struct.unpack_from('<Q',data,DC_OFF+vt+off-DC_VA)[0]; return v & 0xFFFFFFFFF
addr_line={}
for i,l in enumerate(lines):
    if re.match(r'^[0-9a-f]{16}\t',l): addr_line[int(l[:16],16)]=i
def ins(a,n=6):
    i=addr_line.get(a); out=[]
    if i is None: return out
    for x in lines[i:i+n]:
        if '\t' in x: out.append(x.split('\t',1)[1].split(' ;')[0].replace('\t',' '))
    return out
def classify(a):
    b=ins(a,6)
    # stub if 'ret' appears within first 4 instructions and no bl/b before it
    for k,x in enumerate(b[:4]):
        if x.startswith('ret'): 
            if all(not y.startswith(('bl ','b ','blr')) for y in b[:k]): return 'STUB: '+'; '.join(b[:k+1])
            break
        if x.startswith(('b ','bl ')): break
    return 'impl'
res={}
for i,l in enumerate(lines):
    m=re.search(r'literal pool for: "\[Python\] (\w+) "',l)
    if not m: continue
    name=m.group(1); api=None
    for j in range(i,min(i+80,len(lines))):
        mm=re.search(r'APICommand(\d+)Get(\w+?)APIEv',lines[j])
        if mm: api=mm.group(2); start=j; break
    if not api: continue
    for j in range(start,start+40):
        mm=re.search(r'ldr\s+(x\d+), \[(x\d+), #0x([0-9a-f]+)\]',lines[j])
        if mm and any(('blr\t'+mm.group(1)) in lines[k] for k in range(j+1,j+10)):
            if api not in VT: break
            off=int(mm.group(3),16); t=slot(VT[api],off)
            res.setdefault(name,[]).append((api,hex(off),hex(t),classify(t))); break
json.dump(res,open('slots.json','w'),indent=0)
stubs={k:v for k,v in res.items() if any(c[3].startswith('STUB') for c in v)}
print(len(res),'resolved;',len(stubs),'with stub targets')
for k in sorted(stubs): print(k, stubs[k])
