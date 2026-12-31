# rekskemma — Fjord brand guide

**Version:** 1.0 · **Project:** open-source inventory management software

## Identity

The merchant vessel represents stored goods in motion: three stacked crates, a broad hull, symmetrical spiral stems, and one continuous negative-space plank line. It evokes Nordic maritime heritage without resorting to a warship or ornate decoration.

Use the lowercase name **rekskemma** consistently. Keep the logo geometry fixed between themes. The crate braces and hull stripe are truly transparent, not white-colored overlays.

## Logo hierarchy

- **Primary:** `rekskemma-stacked-fjord.svg` on light or off-white surfaces. Use on large brand placements, splash screens and project documentation.
- **Horizontal:** `rekskemma-horizontal-fjord.svg` for app headers, README banners, and compact navigation. Use the dark variant on dark surfaces.
- **Mark:** `rekskemma-mark-fjord.svg` when the product is already identified in surrounding UI. Use a tile icon where a square format is required.
- **Wordmark only:** use when a ship icon is already adjacent, or horizontal space is unusually constrained.
- **Dark:** sea mist hull and a lighter copper cargo fill; designed for dark backgrounds.
- **Monochrome:** navy or white versions for single-color use. Avoid a single-color image that blends with its background.

Allow clearspace around the main logo at least equal to half the height of one cargo crate. Maintain the supplied aspect ratio. A practical minimum is a 120px-wide horizontal lockup or an approximately 140px-wide stacked lockup; use the symbol-only or app-icon asset below that. At 48px and smaller, use the simplified raster favicon or favicon SVG, which intentionally removes crate cross-bracing for legibility. Illustrations or alternate colors must not be confused with the primary brand.

## Color system

| Role | Color | Hex |
|---|---|---|
| Primary / Fjord | Maritime navy | `#132F43` |
| Accent / Copper | Burnished copper | `#B76A42` |
| Light canvas | Parchment | `#F8F5EF` |
| Light surface | White | `#FFFFFF` |
| Dark canvas | Night | `#0D202F` |
| Dark foreground / mark | Sea mist | `#E8F0F4` |
| Dark accent / mark | Copper light | `#E5A57D` |
| Light accessible accent text | Copper deep | `#985232` |
| Light muted text | Slate | `#50636F` |
| Dark muted text | Fog | `#9EB1BD` |
| Light border | Mist | `#D4DCE0` |
| Dark border | Steel | `#496273` |

Fjord is the dominant brand color; Copper is an accent, not a competing primary action color. In an inventory UI, preserve meaning: use separate semantic status colors and always pair status with text and/or icons.

### Contrast guidance

WCAG contrast ratios, calculated from the proposed flat sRGB colors:

- Fjord on parchment: **12.74:1**
- White on Fjord: **13.86:1**
- Copper deep on white: **5.85:1**, on parchment: **5.38:1**
- Copper on white: **4.07:1**, so use the darker copper-deep token for normal-sized accent text on light surfaces.
- Sea mist on Night: **14.39:1**
- Copper light on Night: **7.91:1**
- Slate on parchment: **5.75:1**; Fog on Night: **7.49:1**

The ratios cover these exact color pairs, not all future app layouts. Validate component states, controls, focus indicators, overlays and text in the actual app.

## Typography

- **Wordmark:** outlined Inter Bold; do not approximate it with editable text when the logo asset is available.
- **UI:** Inter (400 for ordinary body copy, 600/700 for labels and headings), with system sans-serif fallback.
- **Technical identifiers:** system monospace; consider tabular numerals for quantities and SKU columns.
- Use restrained spacing, readable hierarchy and clear labels. Avoid ornate Viking-inspired display fonts for UI text.

## Application icon

The primary tile is a rounded navy square, with a pale ship and light copper cargo. The maskable tile is opaque and places the mark inside the central safe zone. The Apple touch icon is square so the platform can apply its own clipping. The micro mark retains the three-crate silhouette while omitting the X-braces.

## Don't

Do not stretch, rotate, add gradients, shadows or outlines to the mark. Do not redraw the wordmark using a different typeface. Do not reverse the copper and navy brand roles arbitrarily, place the light variant on a light background, or reproduce detailed bracing at favicon scale.

## Voice

Use direct, practical language. Prefer “inventory”, “stock”, “locations”, and “movement” where those terms fit the product. Keep technical docs plain and accessible. Avoid nautical metaphors in operational UI where they would obscure the user's task.

Optional short descriptor: **Inventory management** (used in the social preview; not an official tagline).
