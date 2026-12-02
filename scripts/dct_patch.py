"""Keep JPEG coefficients outside the cleaned watermark blocks unchanged."""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

import jpeglib
import numpy as np


def verify_stored_patch(source: str | Path, destination: str | Path,
                        bounds: list[int]) -> dict:
    """Verify a reviewed manual repair stayed inside its declared JPEG blocks."""
    before, after = jpeglib.read_dct(str(source)), jpeglib.read_dct(str(destination))
    before.load(); after.load()
    if (before.width,before.height)!=(after.width,after.height):
        raise ValueError('Stored repair changed image dimensions')
    if not np.array_equal(before.qt,after.qt) or not np.array_equal(before.samp_factor,after.samp_factor):
        raise ValueError('Stored repair changed JPEG quantization or sampling')
    x1,y1,x2,y2 = bounds
    if not (0<=x1<x2<=before.width and 0<=y1<y2<=before.height):
        raise ValueError('Invalid manual repair bounds')
    mask=np.zeros((before.height,before.width),dtype=bool)
    mask[y1:y2,x1:x2]=True
    factors=np.asarray(before.samp_factor)
    total=changed=0
    for old,new,factor in zip([before.Y,before.Cb,before.Cr],[after.Y,after.Cb,after.Cr],factors):
        if old is None or new is None or old.shape!=new.shape:
            raise ValueError('Stored repair changed JPEG channels')
        allowed=block_mask(mask,old.shape,int(factors[:,0].max()//factor[0]),int(factors[:,1].max()//factor[1]))
        if not np.array_equal(old[~allowed],new[~allowed]):
            raise ValueError('Stored repair changed coefficients outside its bounds')
        total+=allowed.size
        changed+=int(np.any(old!=new,axis=(-2,-1)).sum())
    return {'jpeg_blocks_total':total,'jpeg_blocks_changed':changed,'outside_blocks_unchanged':True}


def block_mask(mask: np.ndarray, shape: tuple, factor_y: int, factor_x: int) -> np.ndarray:
    height, width = shape[:2]
    dy, dx = 8*factor_y, 8*factor_x
    padded = np.zeros((height*dy,width*dx),dtype=bool)
    padded[:mask.shape[0],:mask.shape[1]] = mask
    return padded.reshape(height,dy,width,dx).any(axis=(1,3))


def save_dct_patch(source: str | Path, destination: str | Path, cleaned: np.ndarray,
                   changed_pixels: np.ndarray, verify: bool = True) -> dict:
    source, destination = Path(source), Path(destination)
    original = jpeglib.read_dct(str(source))
    original.load()
    if cleaned.shape[:2] != (original.height,original.width):
        raise ValueError('Restoration changed image dimensions')
    if changed_pixels.shape != cleaned.shape[:2]:
        raise ValueError('Mask dimensions differ')
    if not changed_pixels.any():
        raise ValueError('No changed pixels to save')
    if original.Cb is None or original.Cr is None:
        raise ValueError('A colored watermark is not expected in a grayscale JPEG')
    arrays = [original.Y,original.Cb,original.Cr]
    factors = np.asarray(original.samp_factor)
    if factors.shape != (3,2) or (factors<=0).any():
        raise ValueError('Unexpected JPEG sampling factors')
    if ((factors.max(axis=0) % factors)!=0).any():
        raise ValueError('Nonintegral JPEG subsampling is unsupported')
    masks = [block_mask(changed_pixels,arr.shape,int(factors[:,0].max()//factor[0]),
                        int(factors[:,1].max()//factor[1]))
             for arr,factor in zip(arrays,factors)]
    kept = [arr[~mask].copy() for arr,mask in zip(arrays,masks)] if verify else None
    destination.parent.mkdir(parents=True,exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(suffix='.jpg',dir=destination.parent)
    os.close(descriptor)
    try:
        spatial = jpeglib.from_spatial(np.ascontiguousarray(cleaned,dtype=np.uint8))
        spatial.samp_factor = original.samp_factor.copy()
        spatial.jpeg_color_space = original.jpeg_color_space
        spatial.write_spatial(temporary,qt=original.qt,quant_tbl_no=original.quant_tbl_no)
        replacement = jpeglib.read_dct(temporary)
        replacement.load()
        if not np.array_equal(replacement.qt,original.qt):
            raise ValueError('Quantization changed during patch encoding')
        for arr,new,mask in zip(arrays,[replacement.Y,replacement.Cb,replacement.Cr],masks):
            if arr.shape != new.shape: raise ValueError('JPEG sampling layout changed')
            arr[mask] = new[mask]
        original.write_dct(str(destination))
        if verify:
            check = jpeglib.read_dct(str(destination)); check.load()
            if (check.height,check.width)!=(original.height,original.width):
                raise ValueError('JPEG dimensions changed')
            if not np.array_equal(check.qt,original.qt): raise ValueError('JPEG quantization changed')
            for arr,keep,mask in zip([check.Y,check.Cb,check.Cr],kept,masks):
                if not np.array_equal(arr[~mask],keep):
                    raise ValueError('A coefficient outside the watermark blocks changed')
        return {'jpeg_blocks_total':sum(mask.size for mask in masks),
                'jpeg_blocks_changed':sum(int(mask.sum()) for mask in masks),
                'outside_blocks_unchanged':bool(verify),'bytes':destination.stat().st_size}
    finally:
        Path(temporary).unlink(missing_ok=True)
