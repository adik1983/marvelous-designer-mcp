#!/usr/bin/env python3
"""Compare ordered OBJ geometry across a native save/reload; no vertex remapping or fit claim."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path

MAX_BYTES=256*1024*1024
MAX_RECORDS=2_000_000


def _hash(path):
    digest=hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda:stream.read(1024*1024),b''):digest.update(chunk)
    return digest.hexdigest()


def _index(token,count):
    value=int(token)
    if value==0:raise ValueError('OBJ indices must not be zero')
    index=value-1 if value>0 else count+value
    if index<0:raise ValueError('relative OBJ index is out of range')
    return index


def read_mesh(path):
    path=Path(path).resolve()
    if path.suffix.lower()!='.obj' or not path.is_file() or not 0<path.stat().st_size<=MAX_BYTES:
        raise ValueError('comparison input must be a nonempty OBJ of at most 256 MiB')
    vertices=[];faces=[];uv_count=normal_count=0;record_count=0
    all_corners=[]
    with path.open('r',encoding='utf-8-sig',errors='strict') as stream:
        for number,line in enumerate(stream,1):
            if len(line)>1024*1024:raise ValueError(f'line {number}: record exceeds one MiB')
            fields=line.split('#',1)[0].split()
            if not fields:continue
            record_count+=1
            if record_count>MAX_RECORDS:raise ValueError('OBJ record budget exceeded')
            tag,values=fields[0],fields[1:]
            if tag in ('v','vt','vn'):
                numbers=[float(value) for value in values]
                if not all(math.isfinite(value) for value in numbers):raise ValueError(f'line {number}: nonfinite coordinate')
                if tag=='v':
                    if len(numbers) not in (3,4,6,7):raise ValueError(f'line {number}: unsupported OBJ vertex record')
                    xyz=numbers[:3]
                    if len(numbers)==4:
                        if numbers[3]==0:raise ValueError(f'line {number}: homogeneous vertex has zero w')
                        xyz=[value/numbers[3] for value in xyz]
                        if not all(math.isfinite(value) for value in xyz):raise ValueError(f'line {number}: invalid normalized vertex')
                    vertices.append(xyz)
                elif tag=='vt':
                    if not 1<=len(numbers)<=3:raise ValueError(f'line {number}: invalid UV record')
                    uv_count+=1
                else:
                    if len(numbers)!=3:raise ValueError(f'line {number}: invalid normal record')
                    normal_count+=1
            elif tag=='f':
                if not 3<=len(values)<=10000:raise ValueError(f'line {number}: invalid face size')
                corners=[]
                for token in values:
                    parts=token.split('/')
                    if len(parts)>3 or not parts[0] or len(parts)==2 and not parts[1] or len(parts)==3 and not parts[2]:
                        raise ValueError(f'line {number}: invalid face reference')
                    corner=[_index(part,count) if part else None for part,count in zip(parts,(len(vertices),uv_count,normal_count))]
                    corners.append(corner)
                faces.append([corner[0] for corner in corners]);all_corners.extend(corners)
            elif tag=='\\' or fields[-1].endswith('\\'):
                raise ValueError('continued OBJ records are unsupported by the ordered comparator')
    if not vertices or not faces:raise ValueError('OBJ contains no mesh')
    for corner in all_corners:
        for index,count in zip(corner,(len(vertices),uv_count,normal_count)):
            if index is not None and index>=count:raise ValueError('OBJ face index is out of range')
    fingerprint=hashlib.sha256(json.dumps(faces,separators=(',',':'),allow_nan=False).encode()).hexdigest()
    return {'path':str(path),'sha256':_hash(path),'vertices':vertices,'faces':faces,'face_fingerprint':fingerprint}


def compare_meshes(before_path,after_path,tolerance=0.00001,units='native_obj_export_scale'):
    if isinstance(tolerance,bool) or not isinstance(tolerance,(int,float)) or not math.isfinite(tolerance) or tolerance<0:
        raise ValueError('tolerance must be a finite nonnegative number in the declared OBJ units')
    if not isinstance(units,str) or not units or len(units)>64:raise ValueError('units must be an explicit label of 1..64 characters')
    before=read_mesh(before_path);after=read_mesh(after_path)
    same_vertices=len(before['vertices'])==len(after['vertices'])
    same_faces=len(before['faces'])==len(after['faces'])
    topology=same_faces and before['face_fingerprint']==after['face_fingerprint']
    distances=[math.dist(a,b) for a,b in zip(before['vertices'],after['vertices'])] if same_vertices else []
    max_distance=max(distances) if distances else None
    coordinates=same_vertices and max_distance is not None and math.isfinite(max_distance) and max_distance<=tolerance
    changed=sum(value>tolerance for value in distances)
    return {'schema_version':'1','passed':bool(topology and coordinates),'comparison':'ordered_vertices_and_ordered_face_vertex_indices',
            'before':{k:v for k,v in before.items() if k not in ('vertices','faces')},
            'after':{k:v for k,v in after.items() if k not in ('vertices','faces')},
            'metrics':{'before_vertices':len(before['vertices']),'after_vertices':len(after['vertices']),
                       'before_faces':len(before['faces']),'after_faces':len(after['faces']),
                       'vertex_count_equal':same_vertices,'face_count_equal':same_faces,'ordered_topology_equal':topology,
                       'ordered_coordinates_within_tolerance':coordinates,'max_vertex_distance':max_distance if max_distance is None or math.isfinite(max_distance) else None,
                       'vertices_outside_tolerance':changed if same_vertices else None,'tolerance':float(tolerance),'units':units},
            'scope':'exported ordered mesh geometry only; no reordering/alignment, texture/UV/shader, solver, avatar fit or complete project-content verification',
            'complete_content_roundtrip_verified':False}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('before',type=Path);parser.add_argument('after',type=Path)
    parser.add_argument('--tolerance',type=float,default=0.00001)
    parser.add_argument('--units',default='native_obj_export_scale')
    parser.add_argument('--output',type=Path)
    args=parser.parse_args()
    try:result=compare_meshes(args.before,args.after,args.tolerance,args.units)
    except (ValueError,OSError) as exc:
        result={'schema_version':'1','passed':False,'error':str(exc),'complete_content_roundtrip_verified':False}
    payload=json.dumps(result,indent=2,allow_nan=False)+'\n'
    if args.output:
        args.output.parent.mkdir(parents=True,exist_ok=True);args.output.write_text(payload,encoding='utf-8')
    print(payload,end='')
    return 0 if result['passed'] else 1


if __name__=='__main__':raise SystemExit(main())
