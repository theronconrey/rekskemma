# README branding snippet

Copy `readme-fjord.svg` and `readme-dark.svg` into your repository's `docs/brand/` directory. Use the following HTML near the top of your README. Change the relative path if you use a different directory.

```html
<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/brand/readme-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/brand/readme-fjord.svg">
    <img alt="rekskemma" src="docs/brand/readme-fjord.svg" width="520">
  </picture>
</p>

<p align="center">Open-source inventory management</p>
```

Keep the rest of the existing README unchanged. PNG equivalents are provided if a renderer does not support SVG. No badges, license claims, repository URLs, or installation commands are assumed.
