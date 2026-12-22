---
paths:
  - "web/**"
  - "design/**"
---
# Rules for the web viewer

Full rules: `docs/05-web-app.md`, and `docs/07-coding-standards.md` for TypeScript.

- TypeScript strict mode, no `any`, no non-null assertions. API types are generated from the OpenAPI schema; never hand-write them.
- `design/` holds one reference HTML file per page and is read-only. Match its layout, spacing, type and colour. Use the tokens in `design/tokens.css`; do not add colours.
- `design/screenshots/` shows each page at 1440px wide, the only width that was checked. At other widths, where a layout breaks, fix it in the spirit of the design system and note what you changed.
- Pass and fail differ by shape and label as well as colour. Touch targets are at least 44px. Text contrast is at least 4.5:1.
- Text in `[BRACKETS]` in a design is a placeholder for real data. Strategy names and numbers in the designs are illustrative.
- Open every page you build in a browser, at desktop and phone widths, before you call it done.
- Everything binds to localhost.
