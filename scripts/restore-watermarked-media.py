#!/usr/bin/env python3
"""Reproduce reviewed watermark repairs, verifying both input and output hashes.

No image is selected by a heuristic during deployment. The reviewed manifest
defines every source hash, target hash and original public path. Existing clean
files are retained, and a mismatch stops publication before any site switch.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import re
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path, PurePosixPath

import jpeglib
import numpy as np
from PIL import Image

from dct_patch import save_dct_patch, verify_stored_patch
from watermark_inverse import clean_image
from watermark_scaled import clean_image as clean_scaled_image

ROOT = Path(__file__).resolve().parents[1]


def sha(path: Path) -> str:
    with path.open('rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest()


def document(path: Path):
    raw = path.read_bytes()
    return json.loads(gzip.decompress(raw) if path.suffix=='.gz' else raw)


def checked_path(value: str) -> str:
    p = PurePosixPath(value)
    if p.is_absolute() or '..' in p.parts or '\\' in value or not p.parts:
        raise ValueError('Unsafe image path')
    if p.suffix.lower() not in {'.jpg','.jpeg','.png','.webp'}:
        raise ValueError('Unexpected image extension')
    return p.as_posix()


def restore_one(task):
    source, output_dir, template_path, row = task
    source, output_dir = Path(source), Path(output_dir)
    if sha(source) != row['before_sha256']:
        raise ValueError('Source image checksum differs: '+row['paths'][0])
    jpeglib.version.set('6b')
    with Image.open(source) as image:
        if image.format != 'JPEG': raise ValueError('Non-JPEG repair was not reviewed')
        original = np.array(image.convert('RGB'))
    if list(original.shape[1::-1]) != row['dimensions']:
        raise ValueError('Source image dimensions differ')
    output = output_dir/(row['after_sha256']+'.jpg')
    if output.exists() and sha(output)==row['after_sha256']:
        return {'before_sha256':row['before_sha256'],'after_sha256':row['after_sha256'],
                'bytes':output.stat().st_size,'reused':True,'paths':len(row['paths'])}
    candidate=output_dir/(row['before_sha256']+'.pending.jpg')
    method=row.get('method','measured_nmarket_inverse')
    if method=='reviewed_manual_patch':
        relative=PurePosixPath(row['replacement_file'])
        if relative.is_absolute() or '..' in relative.parts or relative.parts[:3]!=('data','watermark-cleanup','manual'):
            raise ValueError('Invalid stored repair path')
        replacement=ROOT.joinpath(*relative.parts)
        if replacement.is_symlink() or not replacement.is_file() or sha(replacement)!=row['after_sha256']:
            raise ValueError('Stored repair checksum differs')
        verification=verify_stored_patch(source,replacement,row['repair_bounds'])
        candidate.write_bytes(replacement.read_bytes())
        details={'method':method}
    elif method in {'measured_nmarket_inverse','measured_nmarket_scaled_inverse'}:
        parameters=row.get('parameters',{})
        allowed={'registration'} if method=='measured_nmarket_scaled_inverse' else {'shift'}
        if set(parameters)-allowed:raise ValueError('Unknown restoration parameter')
        if method=='measured_nmarket_scaled_inverse' and 'registration' not in parameters:
            raise ValueError('Reduced image is missing its reviewed registration')
        restore=clean_scaled_image if method=='measured_nmarket_scaled_inverse' else clean_image
        cleaned, mask, details = restore(original,template_path,kind=row['kind'],**parameters)
        if not np.array_equal(cleaned[~mask],original[~mask]):
            raise ValueError('Restoration changed pixels outside its mask')
        verification = save_dct_patch(source,candidate,cleaned,mask,verify=True)
    else:raise ValueError('Unknown reviewed repair method')
    if sha(candidate) != row['after_sha256']:
        raise ValueError('Restored image checksum differs from the reviewed output: '+row['paths'][0])
    if candidate.stat().st_size != row['after_bytes']:
        raise ValueError('Restored image byte count differs')
    os.replace(candidate,output)
    return {'before_sha256':row['before_sha256'],'after_sha256':row['after_sha256'],
            'bytes':output.stat().st_size,'paths':len(row['paths']),**verification,**details}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    source=ap.add_mutually_exclusive_group(required=True)
    source.add_argument('--snapshot-root',type=Path)
    source.add_argument('--site-root',type=Path)
    ap.add_argument('--output-dir',type=Path)
    ap.add_argument('--manifest',type=Path,default=ROOT/'data/watermark-cleanup/manifest.json.gz')
    ap.add_argument('--template',type=Path,default=ROOT/'data/watermark-cleanup/template.npz')
    ap.add_argument('--workers',type=int,default=4)
    ap.add_argument('--apply',action='store_true',help='Replace reviewed paths in a build staging tree')
    ap.add_argument('--allow-missing',action='store_true',help='Incomplete non-publishing CI previews only; writes complete=false receipt')
    ap.add_argument('--verify-output',action='store_true',help='All outputs are always verified; explicit deployment flag')
    args=ap.parse_args()
    if args.apply and not args.site_root: raise ValueError('--apply requires --site-root')
    manifest=document(args.manifest)
    if manifest.get('schema')!=1: raise ValueError('Unsupported repair manifest')
    if sha(args.template)!=manifest['template_sha256']: raise ValueError('Template checksum mismatch')
    rows=manifest['images']
    seen=set()
    for row in rows:
        for key in ('before_sha256','after_sha256'):
            if not re.fullmatch('[a-f0-9]{64}',row[key]): raise ValueError('Invalid image digest')
        if not row['paths']:raise ValueError('Repair has no target path')
        for path in row['paths']:
            path=checked_path(path)
            if path in seen: raise ValueError('Duplicate target path')
            seen.add(path)
    if len(seen)!=manifest['changed_paths']:raise ValueError('Manifest target count differs')
    temporary=None
    if args.output_dir is None:
        temporary=tempfile.TemporaryDirectory(prefix='mainhall-repaired-')
        output_dir=Path(temporary.name)
    else: output_dir=args.output_dir.resolve()
    blobs=output_dir/'blobs';blobs.mkdir(parents=True,exist_ok=True)
    tasks=[];already=0;missing=[];active_rows=[]
    if args.snapshot_root:
        snap=document(args.snapshot_root/'manifest.json')
        bypath={r['path']:r for r in snap['files']}
        if snap['release']!=manifest['source_release']:raise ValueError('Snapshot release differs')
        for row in rows:
            for path in row['paths']:
                item=bypath[path]
                if item['sha256']!=row['before_sha256']:raise ValueError('Snapshot image checksum differs')
            original=args.snapshot_root/bypath[row['paths'][0]]['blob']
            tasks.append((str(original),str(blobs),str(args.template),row))
            active_rows.append(row)
    else:
        site=args.site_root.resolve(strict=True)
        for row in rows:
            absent=[path for path in row['paths'] if not (site/path).is_file()]
            if absent and args.allow_missing:
                missing.extend(absent)
                continue
            candidates=[]
            for path in row['paths']:
                image=site/path
                if image.is_symlink() or not image.is_file():raise ValueError('Missing or linked build image: '+path)
                digest=sha(image)
                if digest==row['before_sha256']:candidates.append(image)
                elif digest!=row['after_sha256']:raise ValueError('Unexpected build image checksum: '+path)
            if candidates:tasks.append((str(candidates[0]),str(blobs),str(args.template),row))
            else:already+=len(row['paths'])
            active_rows.append(row)
    results=[]
    with ProcessPoolExecutor(max_workers=max(1,min(8,args.workers))) as pool:
        pending=[pool.submit(restore_one,task) for task in tasks]
        for future in as_completed(pending):
            results.append(future.result())
            if len(results)%250==0 or len(results)==len(tasks):
                print(json.dumps({'verified_unique':len(results),'total_unique':len(tasks)}),flush=True)
    if args.apply:
        for row in active_rows:
            payload=blobs/(row['after_sha256']+'.jpg')
            for path in row['paths']:
                target=site/path
                if sha(target)==row['after_sha256']:continue
                if sha(target)!=row['before_sha256']:raise ValueError('Build image changed during verification')
                data=payload.read_bytes()
                fd,tmp=tempfile.mkstemp(prefix='.watermark-',suffix='.new',dir=target.parent)
                try:
                    with os.fdopen(fd,'wb') as stream:stream.write(data)
                    os.chmod(tmp,target.stat().st_mode & 0o777)
                    os.replace(tmp,target)
                finally:Path(tmp).unlink(missing_ok=True)
        for row in active_rows:
            for path in row['paths']:
                if sha(site/path)!=row['after_sha256']:raise ValueError('Final build image verification failed')
    report={'schema':1,'source_release':manifest['source_release'],'reviewed_unique':len(rows),
            'reviewed_paths':len(seen),'already_clean_paths':already,'reproduced_unique':len(results),
            'outside_jpeg_blocks_unchanged':True,'images_deleted':0,'applied_to_staging':bool(args.apply),
            'complete':not missing,'missing_paths':len(missing)}
    (output_dir/'verification.json').write_text(json.dumps(report,indent=2)+'\n')
    if args.apply:(site/'media-cleanup-status.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report),flush=True)
    if temporary:temporary.cleanup()


if __name__=='__main__':main()
