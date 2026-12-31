# rekskemma
Brand kit v1.0 · 2026-12-27

An identity for an open-source inventory management system. The mark is a Norse merchant vessel with three stacked cargo crates, spiral stems and a single flowing plank line. The Fjord palette pairs maritime navy with copper.

![Brand board](brand/brand-board.png)

## What is included

| Folder | Use |
|---|---|
| `logos/` | Transparent vector and raster primary, horizontal, symbol-only and wordmark lockups, with dark-surface and monochrome options |
| `web/` | Browser favicons, iOS touch icon, PWA app and maskable icons, manifest, CSS variables and integration example |
| `github/` | Repository avatar, README logos for light/dark theme, copy-ready README snippet and 1280 × 640 social preview |
| `brand/` | Brand board, usage guide and JSON design tokens |
| `source/` | Editable SVG paths in the supplied logo files and the reproducible asset build script |

## Quick start: web application

1. Copy the contents of `web/` into your application's public directory (or equivalent static asset root).
2. Copy `logos/` into `public/brand/` so the app can serve `/brand/rekskemma-horizontal-fjord.svg` and the dark counterpart.
3. See `web/integration.html` for the favicon links, theme-aware logo, CSS import and manifest wiring. Adjust paths for applications served below a subpath.
4. Merge the included `manifest.webmanifest` fields into any existing manifest; preserve the app's existing start URL, scope and install behavior.
5. Include `brand.css` or import the tokens into your design system.

## Quick start: GitHub

Copy `github/readme-fjord.svg` and `github/readme-dark.svg` into `docs/brand/` of the repository. Paste the snippet from `github/readme-snippet.md` into the project's README. Use `github/avatar.png` for an organization or project avatar and `github/social-preview.png` for repository social imagery.

The kit is applied to the rekskemma app: its copies of these files are in `app/static/brand/`.

## Updating the kit

The kit is ordinary files on the main branch; there is no separate branch for it.

1. Change the SVG sources in `logos/`, `brand/` or `source/`.
2. Re-export the PNGs and icons with `source/build_assets.py` (see `source/README.md`).
3. Copy the app's set (the icons, the manifest and the two logos it uses) into `app/static/brand/`.
4. Commit all of it together, so the kit and the app never disagree.

## Sources and licensing

The wordmark is outlined Inter Bold. Inter is an open-source typeface; no external font binary is included, and existing SVG logo assets do not need a font installation. The optional build script needs a local Inter Bold TTF, fontTools, Pillow and Inkscape.

These files are copyright Theron Conrey, all rights reserved, and are not covered by the Apache License that applies to the rest of the repository. The name and logo are trademarks. `LICENSE.md` in this folder and `TRADEMARKS.md` at the top of the repository say how they may be used.
