"""Measured Nmarket watermark inverse and narrowly bounded photo contour restoration.
No generative image reconstruction. Plan mode never inpaints source geometry/text.
Source pixels outside the returned mask remain byte-for-byte identical as decoded.
"""
from pathlib import Path
from functools import lru_cache
import numpy as np
from PIL import Image
from scipy.ndimage import binary_dilation,binary_erosion
import cv2
cv2.setNumThreads(1)
BASE=Path(__file__).parent
X0,X1,Y0,Y1=-65,178,-150,82

@lru_cache(maxsize=3)
def load_template(path=None):
 p=Path(path) if path else BASE.parent/'data/watermark-cleanup/template.npz'
 with np.load(p) as data:T={k:data[k]for k in data.files}
 return T

def clean_image(array,template=None,*,kind='plan',scale=None,shift=(0,0)):
 """Return (RGB uint8 image, changed-region bool mask, measurement metadata).
 kind='photo' enables 5-pixel contour correction with strong source-edge protection. 'plan' preserves all
 line/text geometry through the measured inverse, without inpainting.
 A scale or integer (dx,dy) can be supplied from a validated logo detector.
 """
 T=load_template(str(template) if template is not None else None) if template is None or isinstance(template,(str,Path)) else template
 original=np.asarray(array,dtype=np.uint8);a=original.copy();h,w=a.shape[:2];cx=w//2;cy=h//2
 if scale is None:scale=min(1.,w/350.,h/294.)
 phase=cx%16
 W=T['white'][phase].astype('float32');alpha=T['alpha'][phase].astype('float32');domain=T['domain'].astype(bool);edges=T['photo_edges'][phase].astype(bool)
 if scale<.99999:
  size=(max(1,round(W.shape[1]*scale)),max(1,round(W.shape[0]*scale)))
  W=np.stack([np.asarray(Image.fromarray(W[:,:,ch]).resize(size,Image.Resampling.BICUBIC))for ch in range(3)],axis=2)
  alpha=np.stack([np.asarray(Image.fromarray(alpha[:,:,ch]).resize(size,Image.Resampling.BILINEAR))for ch in range(3)],axis=2)
  domain=np.asarray(Image.fromarray(domain.astype('uint8')*255).resize(size,Image.Resampling.NEAREST))>0
  edges=np.asarray(Image.fromarray(edges.astype('uint8')*255).resize(size,Image.Resampling.NEAREST))>0
 x0=cx+round(X0*scale)+int(shift[0]);y0=cy+round(Y0*scale)+int(shift[1]);x1=x0+W.shape[1];y1=y0+W.shape[0]
 left=max(0,x0);top=max(0,y0);right=min(w,x1);bottom=min(h,y1)
 sx=left-x0;sy=top-y0;sw=max(0,right-left);sh=max(0,bottom-top)
 if sw==0 or sh==0:raise ValueError('Watermark template outside source image')
 W=W[sy:sy+sh,sx:sx+sw];alpha=alpha[sy:sy+sh,sx:sx+sw];domain=domain[sy:sy+sh,sx:sx+sw];edges=edges[sy:sy+sh,sx:sx+sw]
 reg=a[top:bottom,left:right]
 restored=np.clip(np.round(255+(reg.astype('float32')-W)/np.maximum(1-alpha,.4)),0,255).astype('uint8')
 reg[domain]=restored[domain]
 mask=np.zeros((h,w),dtype=bool);mask[top:bottom,left:right]=domain
 meta={'kind':kind,'scale':float(scale),'phase':int(phase),'shift':list(shift),'bbox':[left,top,right,bottom],'mask_pixels':int(mask.sum()),'photo_edge_pixels':0,'white_background_pixels':0}
 if kind=='photo':
  edge_mask=np.zeros((h,w),dtype=np.uint8);edge_mask[top:bottom,left:right]=edges*255
  edge_mask[~mask]=0
  source_gray=cv2.GaussianBlur(cv2.cvtColor(a,cv2.COLOR_RGB2GRAY),(5,5),1.2)
  structure=binary_dilation(cv2.Canny(source_gray,70,140)>0,iterations=1)
  edge_mask[structure]=0
  a=cv2.inpaint(a,edge_mask,3.,cv2.INPAINT_NS)
  meta['photo_edge_pixels']=int(np.count_nonzero(edge_mask))
 else:
  # Remove only near-white JPEG residue in demonstrably blank white regions;
  # protect a two-pixel neighborhood around every nonwhite line/glyph pixel.
  reg=a[top:bottom,left:right]
  darkest=reg.min(axis=2);spread=reg.max(axis=2).astype(int)-darkest.astype(int)
  geometry=binary_dilation(darkest<230,iterations=2)
  white=domain&~geometry&(darkest>=249)&(reg.mean(axis=2)>=252)&(spread<=6)
  reg[white]=255;meta['white_background_pixels']=int(white.sum())
 assert np.array_equal(a[~mask],original[~mask]),'Cleaner changed source outside model mask'
 return a,mask,meta

