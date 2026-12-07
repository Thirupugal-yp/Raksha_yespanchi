# YP-Raksha Product Documentation Pack

**Document Version:** 1.5  
**Product:** YP-Raksha Enterprise AI Gateway & Governance  
**Date:** December 2026

Client-delivery documentation set with title page (product name + version **1.5**) and continuous page numbering in PDF exports.

## Documents

| # | Document | Markdown | HTML | PDF |
|---|----------|----------|------|-----|
| 1 | Administrator Manual | [01-admin-manual.md](01-admin-manual.md) | [html/](html/01-admin-manual.html) | [pdf/](pdf/01-admin-manual.pdf) |
| 2 | User Manual | [02-user-manual.md](02-user-manual.md) | [html/](html/02-user-manual.html) | [pdf/](pdf/02-user-manual.pdf) |
| 3 | Technical Document | [03-technical-document.md](03-technical-document.md) | [html/](html/03-technical-document.html) | [pdf/](pdf/03-technical-document.pdf) |
| 4 | Product Datasheet | [04-product-datasheet.md](04-product-datasheet.md) | [html/](html/04-product-datasheet.html) | [pdf/](pdf/04-product-datasheet.pdf) |
| 5 | Feature Document | [05-feature-document.md](05-feature-document.md) | [html/](html/05-feature-document.html) | [pdf/](pdf/05-feature-document.pdf) |

## Architecture diagram

Full architecture asset (embedded in Technical Document and Datasheet):

- [`_shared/assets/yp-raksha-architecture.svg`](_shared/assets/yp-raksha-architecture.svg)
- Source of truth also at [`../architecture/yp-raksha-architecture.svg`](../architecture/yp-raksha-architecture.svg)

## Rebuild

```bash
# Markdown → HTML (title pages)
node docs/product-pack/_shared/build-html.mjs

# HTML → PDF (requires Google Chrome on macOS)
node docs/product-pack/_shared/build-pdf.mjs
```
