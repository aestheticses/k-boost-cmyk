# k-boost-cmyk

**K-boost CMYK conversion** — re-separate images for a given CMYK print condition while
keeping the *colour* (Lab) and replacing much of the CMY with black ink.

Use it when you need to print photos/catalogues on a CMYK press and want to:

- **cut total ink coverage (TAC)** — less CMY, more K, faster drying, less set-off
- **keep the appearance** — measured ΔE stays low (typically < 1.5 on the standard samples)
- **avoid dirty blacks** — large grey/white areas go to mostly-K separation with a small CMY trim
- **keep colour plates where they matter** — saturated areas take a chroma-first path instead

![GUI](docs/images/gui.png)

## What it is not

- It is **not** a colour-management replacement: it does one job (K-boost / GCR-style
  re-separation for a target profile), driven by an ICC profile **you** supply.
- It ships **no ICC profile and no LUT** (see [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md)).
  You build the LUT once from your own printer profile (~12 min), then convert as many
  images as you like.
- It makes no claim of being a "perfect" GCR engine — the two-path design is tuned for
  product/interior photography, not for artwork or spot-colour work.

## How it works (short version)

```
image ──▶ Lab ──▶ [colour-area routing] ──┬─▶ lo LUT  (aggressive K, grey/white areas)
                                          └─▶ hi LUT  (chroma-first, saturated areas)
                                                       └─▶ CMYK (JPEG q100 4:4:4 / transparent PSD)
```

- The LUTs are **cylindrical** `(L, C_rel, h)` grids (120 × 65 × 120), built from the
  target ICC's B2A table plus a K-selection solver, then smoothed twice to remove
  K stair-steps.
- Routing uses the **coloured-area fraction** (`mean(C* > 5)`), not the old v-criterion.
- Optional per-image passes: RGB shadow lift, 16-bit noise, Bayer dither at 8-bit
  quantisation, 8-bit step softening (band-split soft threshold), V-criterion pure-K
  protection, wood-tone guard, light-grey CMY blend.
- Every run writes `run_config.json` so a job is reproducible.

## Install

```bash
git clone https://github.com/<you>/k-boost-cmyk.git
cd k-boost-cmyk
pip install numpy Pillow psd-tools tifffile
pip install tkinterdnd2     # only for the GUI
pip install torch           # optional GPU acceleration for LUT interpolation
```

Requires Python 3.10+. On Windows the lcms2 runtime (`scripts/liblcms2-2.dll`) is bundled.

## Quick start

**1. Get a CMYK printer profile** you are allowed to use — e.g. from your Adobe/Corel
install directory, or from your print shop. The profile must be CMYK and have a B2A table.

**2. Build the LUT once** (~12 min on CPU):

```bash
python cli/build_lut.py --icc "C:/Profiles/JapanColor2001Coated.icc" --out luts/japan2001
```

TAC / K limits are recommended from the profile name and can be overridden
(`--tac 300 --kmax 90`). Different print conditions need different limits.

**3. Convert** — CLI:

```bash
python cli/run.py --out out --lut-dir luts/japan2001 --prefix CMYK_ --prefix-hi HI_ ./images
```

or GUI:

```bash
python gui/app.py
```

See **[docs/icc-workflow.md](docs/icc-workflow.md)** for profile sourcing, TAC/K tables,
build times and rebuild rules.

## Parameters

22 adjustable parameters (11 main + 11 advanced), all documented with their physical
meaning in Chinese and English:

- [docs/switches.en.md](docs/switches.en.md)
- [docs/switches.zh.md](docs/switches.zh.md)

Two of them (`tac_max`, `k_max`) are **build-time** limits: they are baked into the LUT,
so changing them requires a rebuild.

## Verified numbers (Japan Color 2001 Coated, standard flow)

| sample | ΔE mean | route |
|---|---|---|
| 1.jpg (high chroma) | 3.71 | hi |
| 3.jpg (high chroma) | 4.26 | hi |
| 18_key-west.jpg (low chroma) | 0.25 | lo |
| 11_plumes.jpg (low chroma) | 0.24 | lo |

Same LUT built twice: byte-identical (`md5` match). Building with another profile
(US Web Coated SWOP v2) produces a healthy LUT (no NaN, K row-step p99 ≈ 0.028,
TAC capped, sane boundaries) — cross-condition ΔE is naturally larger.

## License

**GPL-3.0-only** — see [LICENSE](LICENSE). Third-party components and the
ICC/LUT non-bundling policy are described in [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).

## Status

Early public release. The core algorithm has been used in production for a product
catalogue, but the packaging, docs and edge cases are still being hardened.
Issues and pull requests are welcome.
