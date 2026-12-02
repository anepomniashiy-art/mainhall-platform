# Reviewed image watermark restoration

This dataset preserves the existing MAINHALL images and their public URLs while
removing the remaining Nmarket, CIAN and fortex overlays. It does not remove
image files, replace photographs with different views, or change floor-plan
geometry.

The reviewed server inventory contains 27,812 image paths and 18,295 unique
files. The repair manifest covers 23,772 paths backed by 15,478 unique JPEGs.
Images already replaced with clean originals are outside this repair manifest.
`review-summary.json` records the full byte verification, visual review and
the limits of restoration from compressed JPEGs.

## Reproducible restoration

`manifest.json.gz` binds each original SHA-256 to a reviewed output SHA-256,
image dimensions and the complete list of existing public paths. It also pins
the measured template and the original server release. A publishing build
refuses missing files, unexpected source bytes and differing restoration
outputs.

The Nmarket repair reverses the measured translucent overlay. Standard images
with an odd height require a one-pixel vertical registration correction; that
correction was confirmed against the original overlay on all 558 such files.
Reduced images use the complete 350-by-293 watermark canvas, bilinear resizing,
ties-to-even dimension rounding and floor centering. Each reviewed registration
is recorded explicitly in the manifest. Plan
restoration preserves line and number geometry. Photo restoration may fill a
narrow damaged contour where the source JPEG has already lost information.

Six images have individually reviewed repairs in `manual/`: three older
CIAN/fortex images, two narrow Nmarket photographs and one pale floor plan.
Their manifest entries declare a restricted repair region. Replay checks that
JPEG coefficients outside that region remain unchanged.

All outputs remain JPEGs with their original dimensions, quantization tables
and chroma sampling. The encoder replaces only JPEG blocks intersecting the
repair region; coefficients outside those blocks remain identical. JPEG
compression prevents a claim of exact recovery of the original hidden pixels.

## Build integration

Install the pinned Python dependencies, then run a normal static build:

```bash
python3 -m pip install -r data/watermark-cleanup/requirements.txt
npm run build:host
```

`scripts/finalize-static-export.mjs` applies the reviewed repairs after the
existing official-photo overlays. It writes `out/media-cleanup-status.json`.
Production packaging requires a complete receipt with zero missing paths.

The repair can also be run explicitly against a hydrated staging export:

```bash
python3 scripts/restore-watermarked-media.py --site-root out --apply
```

Unpublished CI screenshots may set `MAINHALL_ALLOW_INCOMPLETE_MEDIA=1` when the
full original catalogue is intentionally unavailable. Such a receipt records
`complete=false` and cannot pass the production verification gate.

The current image-only publication uses a hardlinked copy of the active
release, writes replacements to new inodes and switches the release symlink
only after checking the entire path set and every replacement hash. The
previous release retains the originals. Unrelated files and existing URLs
remain unchanged.

New catalogue images need their own source review and manifest entry. The
production replay does not guess which unreviewed files should be modified.
