#!/usr/bin/env python3
# SPDX-License-Identifier: EUPL-1.2
"""Selective relative-E patch, never a global/native filament-flow claim.
Apply ONLY after a successful check_t005_gcode gate. All other bytes survive.
"""
from decimal import Decimal, ROUND_HALF_EVEN
from pathlib import Path
import hashlib, json, re, sys
ROLES={'Outer wall','Inner wall','Sparse infill','Internal solid infill','Top surface','Bottom surface','Internal Bridge','Bridge','Gap infill'}
TOKEN=re.compile(r'(?<!\S)E([-+]?(?:\d+(?:\.\d*)?|\.\d+))(?=\s|$)')
def transform(text):
 parts=text.split("\n")
 lines=[line + "\n" for line in parts[:-1]] + [parts[-1]]
 out=[]; changed=[]; layer=0; role=''; active=False; relative=False; absolute=False
 debt=Decimal(0); before=Decimal(0); after=Decimal(0); protected=[]
 for n,line in enumerate(lines,1):
  raw_code, sep, comment=line.partition(';')
  code=raw_code.strip(' \t\r\n'); op=code.split()[0] if code else ''
  if not code and sep:
   comment=comment.strip()
   if comment=='LAYER_CHANGE': layer+=1; role=''
   if comment.startswith('TYPE:'): role=comment[5:].strip()
   if comment.startswith('printing object '): active=True; role=''
   if comment.startswith('stop printing object '): active=False; role=''
  if op in {'G91','M82'}: raise ValueError(f'{n}: unsupported mode')
  if op=='G90': absolute=True; relative=False
  if op=='M83': relative=True
  m=TOKEN.search(code)
  replace=False
  if op in {'G0','G1'} and m:
   if not (absolute and relative): raise ValueError(f'{n}: unknown XYZ/E mode')
   e=Decimal(m[1]); planar=bool(re.search(r'(?:^|\s)[XY][-+.\d]',code))
   if e<0: debt-=e
   elif e>0 and debt>0:
    if planar or abs(e-debt)>Decimal('.0001'): raise ValueError(f'{n}: ambiguous recovery')
    debt=Decimal(0)
   elif e>0 and planar and active and layer>=2:
    if role in ROLES: replace=True
    elif role not in {'Skirt','Brim','Custom'}: raise ValueError(f'{n}: unknown deposition role {role}')
   if replace:
    scaled=(e*Decimal('1.03')).quantize(Decimal('.000001'),rounding=ROUND_HALF_EVEN)
    # Match offsets are against code without leading whitespace; generated Orca lines have none.
    if line[:len(line)-len(line.lstrip())]: raise ValueError('indented motion unsupported')
    line=line[:m.start(1)]+format(scaled,'.6f')+line[m.end(1):]
    changed.append(n); before+=e; after+=scaled
  if not replace: protected.append(line)
  out.append(line)
 if not changed: raise ValueError('no eligible second-layer object deposition')
 result=''.join(out)
 return result,{'strategy':'selective relative E only, object layers >=2; native filament flow remains 1.0','factor':'1.03','rounding_mm_E':'0.000001 HALF_EVEN','changed_lines':changed,'changed_count':len(changed),'selected_E_before_mm':str(before),'selected_E_after_mm':str(after),'selected_E_ratio':str(after/before),'protected_lines_byte_identical':True,'protected_lines_sha256':hashlib.sha256(''.join(protected).encode()).hexdigest(),'input_sha256':hashlib.sha256(text.encode()).hexdigest(),'output_sha256':hashlib.sha256(result.encode()).hexdigest(),'native_statistics':'Native footer/config statistics describe unpatched flow1.0; use audit for additional deposited E, not as measured filament consumption.'}
if __name__=='__main__':
 raise SystemExit('No standalone repatching. Use scripts/run_t005_candidates.sh for fresh native controls and gated output.')
