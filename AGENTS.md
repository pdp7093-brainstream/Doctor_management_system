# Project rules for AI assistants

- Never open or read `.env`.
- Never delete or consolidate existing CSS rules. Only append new rules at the end of the page-specific CSS file.
- Do not edit `static/assets/css/components.css` unless the task explicitly says so.
- Do not touch `static/assets/css/main.css` (public site) for doctor-panel tasks.
- After any CSS change, bump the `?v=` number and run `python scripts/ui_check.py`.
- Never commit `staticfiles/`, `settings.py`, `.env`, `*.xlsx`, or `*.csv`.

Add to AGENTS.md under a "Design standard" heading (keep existing content):
## Design standard
- Every UI change must look elegant and professional and match the Hitshree Ayurvedic vibe: brand green #015315, accent #FD6801 only for primary/active, Cormorant Garamond headings, Roboto/Inter body, soft shadows, 14–16px radius, spacing 8/12/16/24, reuse components.css; no new colours or random styles.
- Forms: grouped sections, prefixes/suffixes (₹, min), helper text, toggles for on/off, inline validation; mobile-friendly.
Be brief. Only read the files and lines you need. Do not explain or summarise; just reply "Done" and the list of files changed.

## Design standard
- Every UI change must look elegant and professional and match the Hitshree Ayurvedic vibe: brand green #015315, accent #FD6801 only for primary/active, Cormorant Garamond headings, Roboto/Inter body, soft shadows, 14–16px radius, spacing 8/12/16/24, reuse components.css; no new colours or random styles.
- Forms: grouped sections, prefixes/suffixes (₹, min), helper text, toggles for on/off, inline validation; mobile-friendly.
