"""Correct full-canvas registration for reduced Nmarket watermark images."""
from pathlib import Path
from functools import lru_cache
import numpy as np
import cv2
from PIL import Image
from watermark_inverse import clean_image as clean_base, load_template, X0, Y0
from scipy.ndimage import binary_dilation
cv2.setNumThreads(1)

@lru_cache(maxsize=32)
def full_canvas(template_path,phase):
 T=load_template(template_path)
 W=T['white'][phase];A=T['alpha'][phase];E=T['photo_edges'][phase];D=T['domain']
 fullw=np.full((293,350,3),255,dtype='float32');fulla=np.zeros_like(fullw);fulld=np.zeros((293,350),dtype='uint8');fulle=np.zeros_like(fulld)
 dx=175+X0;dy=147+Y0;srcx=max(0,-dx);srcy=max(0,-dy);dstx=max(0,dx);dsty=max(0,dy);ww=min(W.shape[1]-srcx,350-dstx);hh=min(W.shape[0]-srcy,293-dsty)
 sl=(slice(dsty,dsty+hh),slice(dstx,dstx+ww));ss=(slice(srcy,srcy+hh),slice(srcx,srcx+ww))
 fullw[sl]=W[ss];fulla[sl]=A[ss];fulld[sl]=D[ss];fulle[sl]=E[ss]
 return fullw,fulla,fulld,fulle

def resize_float(a,size,resampling):
 return np.stack([np.asarray(Image.fromarray(a[:,:,c]).resize(size,resampling))for c in range(3)],axis=2)

def _inverse_registered(array,template=None,*,kind='plan',registration=None):
 a=np.asarray(array);h,w=a.shape[:2];phase=(w//2)%16;s=min(1.,w/350.,h/293.)
 if s>=1:
  return clean_base(a,template,kind=kind,shift=(0,h%2))
 fullw,fulla,fulld,fulle=full_canvas(str(template)if template else None,phase)
 width_limited=w/350.<=h/293.
 if width_limited:
  tws=[w];base=293*w/350.;ths=list(range(max(1,int(base)-1),min(h,int(base)+2)+1))
 else:
  ths=[h];base=350*h/293.;tws=list(range(max(1,int(base)-1),min(w,int(base)+2)+1))
 obs=a[:,:,0].astype('float32')-a[:,:,2].astype('float32');obs=obs-cv2.GaussianBlur(obs,(0,0),1.6)
 if registration is None:
  candidates=[]
  for tw in tws:
   for th in ths:
    for kernel in [Image.Resampling.BICUBIC,Image.Resampling.LANCZOS,Image.Resampling.BILINEAR]:
     W=resize_float(fullw,(tw,th),kernel);D=np.asarray(Image.fromarray(fulld).resize((tw,th),Image.Resampling.NEAREST)).astype(bool)
     pred=W[:,:,0]-W[:,:,2];pred=pred-cv2.GaussianBlur(pred,(0,0),1.6)
     valid=D&(np.abs(pred)>1.5);pt=pred[valid];penergy=np.sum(pt*pt)
     for x in sorted(set([(w-tw)//2,(w-tw+1)//2])):
      for y in sorted(set([(h-th)//2,(h-th+1)//2])):
       yy=obs[y:y+th,x:x+tw][valid];corr=float(np.sum(pt*yy)/np.sqrt(max(penergy*np.sum(yy*yy),1e-8)))
       candidates.append((corr,tw,th,x,y,kernel,W,D))
  best=max(candidates,key=lambda x:x[0]);corr,tw,th,x,y,kernel,W,D=best
 else:
  tw,th=map(int,registration['canvas']);x,y=map(int,registration['origin']);kernel=Image.Resampling(int(registration['resampling']))
  if not (0<tw<=w and 0<th<=h and 0<=x<=w-tw and 0<=y<=h-th):
   raise ValueError('Invalid registered watermark canvas')
  W=resize_float(fullw,(tw,th),kernel);D=np.asarray(Image.fromarray(fulld).resize((tw,th),Image.Resampling.NEAREST)).astype(bool)
  corr=None
 A=resize_float(fulla,(tw,th),Image.Resampling.BILINEAR);E=np.asarray(Image.fromarray(fulle).resize((tw,th),Image.Resampling.NEAREST)).astype(bool)
 small={'white':{phase:W},'alpha':{phase:A},'domain':D,'photo_edges':{phase:E}}
 b,m,meta=clean_base(a,small,kind=kind,scale=1,shift=(x-(w//2+X0),y-(h//2+Y0)))
 meta.update({'scale':s,'canvas':[tw,th],'canvas_origin':[x,y],'source_chroma_corr':corr,'resampling':int(kernel),'canvas_registration':True})
 return b,m,meta


def _chroma_refine(a,domain,radius=3,sigma_y=12.,sigma_s=2.):
 out=a.copy();f=a.astype('float32');Y=f @ np.array([.299,.587,.114],dtype='float32');U=f[:,:,2]-Y;V=f[:,:,0]-Y
 pY=np.pad(Y,radius,mode='edge');pU=np.pad(U,radius,mode='edge');pV=np.pad(V,radius,mode='edge');h,w=Y.shape;Us=np.zeros_like(Y);Vs=np.zeros_like(Y);weight=np.zeros_like(Y)
 for dy in range(-radius,radius+1):
  for dx in range(-radius,radius+1):
   yy=pY[radius+dy:radius+dy+h,radius+dx:radius+dx+w];uu=pU[radius+dy:radius+dy+h,radius+dx:radius+dx+w];vv=pV[radius+dy:radius+dy+h,radius+dx:radius+dx+w]
   ww=np.exp(-((yy-Y)/sigma_y)**2/2-(dx*dx+dy*dy)/(2*sigma_s*sigma_s));Us+=uu*ww;Vs+=vv*ww;weight+=ww
 U=Us/weight;V=Vs/weight;R=Y+V;B=Y+U;G=(Y-.299*R-.114*B)/.587;rgb=np.clip(np.round(np.stack([R,G,B],axis=2)),0,255).astype('uint8');out[domain]=rgb[domain]
 return out

def _flat_refine(a,domain,edge_mask):
 out=a.copy();yy,xx=np.where(domain)
 if len(xx)==0:return out,0
 x0=max(0,int(xx.min())-12);x1=min(a.shape[1],int(xx.max())+13);y0=max(0,int(yy.min())-12);y1=min(a.shape[0],int(yy.max())+13)
 f=a[y0:y1,x0:x1].astype('float32');d=domain[y0:y1,x0:x1];e=edge_mask[y0:y1,x0:x1];e=binary_dilation(e,iterations=2)&d;valid=(~binary_dilation(e,iterations=1));Y=f@np.array([.299,.587,.114],dtype='float32');bins=np.clip(np.round(Y/8),0,32).astype('uint8');target=out[y0:y1,x0:x1];total=np.zeros_like(d)
 for level in np.unique(bins[e]):
  center=float(level)*8.;v=(valid&(np.abs(Y-center)<28)).astype('float32');vf=f*v[:,:,None];vff=f*f*v[:,:,None];candidate=e&(bins==level)
  for radius in [4,7,10]:
   size=radius*2+1;count=cv2.boxFilter(v,-1,(size,size),normalize=False);mean=cv2.boxFilter(vf,-1,(size,size),normalize=False)/np.maximum(count[:,:,None],1);var=cv2.boxFilter(vff,-1,(size,size),normalize=False)/np.maximum(count[:,:,None],1)-mean*mean;diff=f-mean
   use=candidate&(np.max(var,axis=2)<25)&(count>=8)&(np.abs(diff@np.array([.299,.587,.114],dtype='float32'))<18)&(np.max(np.abs(diff),axis=2)<45)
   target[use]=np.clip(np.round(mean[use]),0,255).astype('uint8');total|=use
 return out,int(total.sum())

def clean_image(array, template=None, *, kind='plan', registration=None):
 """Return RGB uint8, exact changed-region mask and reproducible metadata.

 Register the complete 350x293 watermark canvas using original source chroma.
 Plans preserve luminance detail during color-fringe reduction and normalize
 only statistically uniform background fields. The plan path never inpaints.
 Photos additionally use the base cleaner's narrowly bounded contour restoration.
 Optional registration reproduces a previously measured canvas without searching.
 """
 original=np.asarray(array,dtype=np.uint8)
 b,mask,meta=_inverse_registered(original,template,kind=kind,registration=registration)
 if meta.get('canvas_registration'):
  h,w=original.shape[:2];phase=(w//2)%16
  _,_,_,E=full_canvas(str(template) if template is not None else None,phase)
  size=tuple(meta['canvas']);es=np.asarray(Image.fromarray(E).resize(size,Image.Resampling.NEAREST)).astype(bool)
  edges=np.zeros_like(mask);x,y=meta['canvas_origin'];edges[y:y+size[1],x:x+size[0]]=es
  b=_chroma_refine(b,mask,radius=4,sigma_y=10.,sigma_s=2.5)
  b,n=_flat_refine(b,mask,edges)
  meta['uniform_background_pixels']=n
  meta['chroma_refinement']='luminance_guided_r4_sigma10'
  meta['background_refinement']='uniform_field_bins8_variance25'
 assert np.array_equal(b[~mask],original[~mask]),'Scaled cleaner changed outside model mask'
 return b,mask,meta
