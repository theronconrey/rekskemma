# Source

Every SVG in `../logos/` is a self-contained editable source (the logo lettering has already been converted to outlines). To regenerate the complete suite, run `python3 source/build_assets.py` from the brand-kit root with Python 3, Pillow, fontTools and Inkscape installed.

The generator requires a local Inter Bold TrueType font. Set the `INTER_BOLD` environment variable to that font's absolute path; the default path is the design environment's Inter Bold font. The script uses original Bézier geometry, consistent crate polygons, and the outlined lettering for all variants. It regenerates the raster assets as well as the SVGs. The included assets can be used without running the generator.

The GitHub preview and board SVG use live text for their captions; the primary logo lockups and wordmark are fully outlined. No font binaries are distributed.
