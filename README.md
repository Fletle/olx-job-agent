# OLX.pl Job Application Agent

A review-first workflow for preparing job applications on OLX.pl via Chrome DevTools Protocol (CDP) with a local deduplication ledger.

## Safety Model

- Operates in **`manual-send` / review-first** mode by default: fills the message field and attaches your configured CV/certificate, then stops before submission so you review and click **Apply** manually.
- Tracks every listing in a local ledger (`state/ledger.json`) to prevent duplicate applications.

## Setup

1. Copy `config.example.json` to `config.json` and fill in your name, city, and local CV paths.
2. Start Chrome with remote debugging enabled on port `9222` and log in to OLX.pl.
3. Run:

```bash
python orchestrator.py audit-tabs
python orchestrator.py prepare-listing --url "https://www.olx.pl/oferta/praca/..." --mode manual-send
python orchestrator.py mark-manual --url "https://www.olx.pl/oferta/praca/..." --note "confirmed manual send"
python orchestrator.py ledger
```

## Components

- `orchestrator.py` — Chrome CDP orchestrator + application ledger.
- `olx_agent.py` — helper for building application drafts and prompts.
- `make_review_packets.py` — generates local review packets for shortlisted offers.
- `scrape_olx.py` — collects OLX listings by keyword and location slug.

## License

[MIT](LICENSE)
