import struct, sys, re, bisect, pickle
data=open('md_arm64.bin','rb').read()
# section info from otool (arm64 slice)
TEXT_ADDR=0x100015860; TEXT_OFF=88160; TEXT_SIZE=0x2356318
CSTR_ADDR=0x102694bd8; CSTR_OFF=40455128; CSTR_SIZE=0x793dc
# vm->file for __TEXT segment: vm = 0x100000000 + off
def off2vm(o): return 0x100000000+o
cstr=data[CSTR_OFF:CSTR_OFF+CSTR_SIZE]
# map all strings
strings={}
pos=0
while pos<len(cstr):
    e=cstr.find(b'\0',pos)
    if e<0: break
    if e>pos: strings[CSTR_ADDR+pos]=cstr[pos:e]
    pos=e+1
refs={}
code=data[TEXT_OFF:TEXT_OFF+TEXT_SIZE]
n=len(code)//4
ins=struct.unpack('<%dI'%n, code[:n*4])
for i in range(n):
    w=ins[i]
    if (w & 0x9F000000)==0x90000000:
        rd=w&31
        immlo=(w>>29)&3; immhi=(w>>5)&0x7FFFF
        imm=(immhi<<2)|immlo
        if imm & (1<<20): imm-= (1<<21)
        pc=TEXT_ADDR+4*i
        page=(pc & ~0xFFF)+(imm<<12)
        for j in range(i+1,min(i+6,n)):
            v=ins[j]
            if (v & 0xFFC00000)==0x91000000 and ((v>>5)&31)==rd:
                t=page+((v>>10)&0xFFF)
                if CSTR_ADDR<=t<CSTR_ADDR+CSTR_SIZE:
                    refs.setdefault(t,[]).append(TEXT_ADDR+4*j)
                break
pickle.dump((strings,refs),open('xref.pkl','wb'))
print(len(strings),len(refs))
