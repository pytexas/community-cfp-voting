# community-cfp-voting

A mobile-first web app where the PyTexas community swipes on anonymized talk proposals.
Organizers use the results as one data point when they pick the program.

## Setup

Run `just setup` to install the Python packages, the Playwright browser, and the frontend assets.
Run `just check` to run ruff, the format check, mypy, and pytest.

WeasyPrint renders the PDF report and needs these system packages:

- libpango-1.0-0
- libpangoft2-1.0-0
- libharfbuzz-subset0

## Frontend Assets

The app serves its own scripts, styles, and fonts, and no page calls another site.
`just assets` downloads the pinned files listed in `scripts/assets.toml` into `src/cfp_voting/static/generated/`, checks each against its sha256, and compiles `src/cfp_voting/static/app.css` with the Tailwind standalone CLI.
The Tailwind binary lands in `.tools/`.

To bump a pinned asset:

1. Change the version in its `url` in `scripts/assets.toml`.
2. Download the new file once and compute its hash with `sha256sum`.
3. Replace the `sha256` value, and for Tailwind do this for each platform entry.
4. Run `just assets`.
   A file whose hash does not match is not written, and the script stops with an error.
