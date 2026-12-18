# community-cfp-voting

A mobile-first web app where the PyTexas community swipes on anonymized talk proposals.
Organizers use the results as one data point when they pick the program.

## Setup

Run `just setup` to install the Python packages, the Playwright browser, and the frontend assets.
Run `just check` to run ruff, the format check, mypy, and pytest on 4 workers.

WeasyPrint renders the PDF report and needs these system packages:

- libpango-1.0-0
- libpangoft2-1.0-0
- libharfbuzz-subset0
- fonts-noto-color-emoji
- fonts-noto-cjk

The two font packages draw emoji and Chinese, Japanese, and Korean characters in a talk title.
Without them the PDF prints empty boxes for those characters.

## Running Locally

Run `just dev` to start the app on `http://127.0.0.1:8000` with voting open.
It runs on `talks.example.json` and a temporary copy of `config.example.toml` with `opens_at` in the past and `closes_at` blank.
The database, the `IP_HASH_KEY`, and the `DASHBOARD_PASSWORD` are throwaway values, so it needs no setup and never touches `data/`.
It removes the temporary files when you stop it.

The voter pages are `/`, `/vote`, `/review`, and `/privacy`.
The deck at `/vote` is an Alpine component in `static/deck.js`.
It shows what `GET /api/deck` and the vote response say, including which answers each card offers, and holds no voting rules.
The buttons work by tap, and the arrow keys, S, and U work on a keyboard.
The API is `GET /api/deck`, `PUT /api/votes/{card_id}`, and `POST /api/undo`.
`GET /health` reports that the app is up, and it also deletes IP hashes once they are due.
Every API route checks, in this order, that the request comes from this site, that voting is open, and that the cookie names a voter.
`PUT /api/votes/{card_id}` then checks the voter's vote limit.
`/review` lists the voter's votes, and `/review?value=yes`, `no`, `super`, or `skip` shows one kind.
`/privacy` is the privacy note, and every page links to it.

## Organizer Dashboard

Open `/dashboard` and the browser asks for a password.
Type the value of `DASHBOARD_PASSWORD` and any user name, or leave the user name blank.
To change the password, set a new `DASHBOARD_PASSWORD` in the environment (or `.env`) and restart the app.
The password may hold any characters, including non-English ones.

The page lists the totals, the flagged voters by reason, the five least-voted talks, the community question results, and every active talk in rank order with its code.
Flagged voters are left out of every number by default.
The link under the title includes them, and the number of flagged voters is always shown.
Click a column heading to sort by it, and click it again to reverse the order.
Equal values stay in rank order.
The sort and the flagged choice are in the page address, so a link keeps both.
`GET /dashboard?sort=share&direction=desc&include_flagged=true` is a valid address.
The sort is one of `rank`, `code`, `title`, `cant_miss_it`, `would_go`, `not_for_me`, `skipped`, or `share`, and the direction is `asc` or `desc`.
Anything else is a 422.

An address gets `dashboard_failures_per_minute` wrong passwords a minute.
After that it gets 429 with `Retry-After`, even for the right password, so the limit cannot be used to find out which guess was right.
Requests with no password do not count.
The dashboard works before voting opens and after it closes, never sets a cookie, and marks every answer with `Cache-Control: no-store`, except the plain 500 page for an unexpected error, which holds no results.

### Groups

The Groups of Similar Talks section puts talks next to each other with their results, one column per talk in rank order.
Make a group with a name of up to 80 characters and at least two talks from the checkbox list.
A talk already in a group shows that group's name, and a talk can be in only one group.
Each group has an edit form for its name and talks, and a button that deletes it.
A group changes no vote and no rank, and it follows the flagged switch like the table.
A withdrawn talk is hidden on the page and stays in its group, so it is back if the talk returns to `talks.json`.
Every change is a form post that needs the password and a request from the site itself, and it returns to the same sort and flagged choice.
A refused change shows its message and what you typed, and saves nothing.

### CSV

`GET /dashboard/results.csv` downloads the results table, with `?include_flagged=true` to include flagged voters.
The columns are `rank`, `code`, `title`, `cant_miss_it`, `would_go`, `not_for_me`, `skipped`, `share`, and `score`, one row per active talk in rank order whatever sort the page has.
`share` is the share who would go from 0 to 1, empty for a talk with no votes, and `score` is the Wilson value that sets the rank, both with four decimals.
Match the rows to committee scores by `code`.
A code or title that starts with `=`, `+`, `-`, `@`, or with a space, tab, line break, or invisible character gets a leading apostrophe, so a spreadsheet reads it as text.
The file is UTF-8 with a byte order mark so Excel shows accents correctly, and its name carries the date in US Central time.

### PDF Report

`GET /dashboard/report.pdf` downloads the results as a PDF, with `?include_flagged=true` to include flagged voters.
The Download PDF Report button on the dashboard does the same and keeps the current flagged choice.
The file is named `community-voting-results-YYYY-MM-DD.pdf`, dated in US Central time.
The sections are always Summary, Top 25, Community Questions, Full Ranking, and How to Read This, in that order.
To change the wording or layout, edit `src/cfp_voting/reports/templates/report.html`.
To change the fonts, colors, or page setup, edit `src/cfp_voting/reports/templates/report.css`.
The report reads only files inside the package, so it never makes a network request.
The ranking explanation comes from `results/service.py`, the same text the dashboard shows.

## Browser Tests

The tests in `tests/browser/` drive the real app in headless Chromium on a 390 by 844 touch screen.
Run them alone with `uv run pytest tests/browser`.
They need `just setup` first, for the Playwright browser and the Tailwind binary.
Every run compiles `app.css` again before the first test, so the tests never see stale styles.
The workers of a parallel run share that one build, and each test gets its own port, database, and temporary folder.
Each test starts its own copy of the app on `localhost` with invented talks, and never touches `data/`.
The contrast tests read the rendered text and background colors from the browser in light and dark mode.
The swipe tests send real mouse events and real touch events (through the browser's debugging protocol), so the browser applies its own scrolling rules.
The flow tests (swap dialog, stopping points, retries, and the review page) step the page's clock by hand, so no test waits a fixed time for a retry.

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

## Configuration

The app reads two data files and a few environment variables.
`config.example.toml` and `talks.example.json` hold invented values you can copy for local development.
Real talks and secrets are never committed, because this repo is public.

### Environment Variables

Copy `.env.example` to `.env` for local development.

| Variable | Required | Default | Meaning |
|---|---|---|---|
| `IP_HASH_KEY` | yes | none | HMAC key for IP hashes and public card IDs, at least 32 characters |
| `DASHBOARD_PASSWORD` | yes | none | The one shared password for `/dashboard`, not empty |
| `DATABASE_PATH` | no | `data/votes.sqlite3` | The SQLite file |
| `TALKS_PATH` | no | `talks.json` | The talks file |
| `CONFIG_PATH` | no | `config.toml` | The config file |
| `TRUSTED_PROXIES` | no | none | Comma-separated addresses whose `X-Forwarded-For` header is believed |
| `LOG_LEVEL` | no | `INFO` | A standard logging level name |

The app refuses to start without `IP_HASH_KEY` and `DASHBOARD_PASSWORD`.

### TRUSTED_PROXIES

The app runs behind a reverse proxy such as Caddy, so the connecting address is the proxy's.
Set `TRUSTED_PROXIES` to the proxy's address or network, for example `172.16.0.0/12` for Docker's default networks.
The app then takes the visitor's address from `X-Forwarded-For` and the scheme from `X-Forwarded-Proto`, but only on a request that arrives from one of those addresses.
Every other request keeps its own address and scheme, and its forwarded headers are ignored.

When `TRUSTED_PROXIES` is missing, every visitor looks like the proxy:

- All visitors share one `requests_per_minute` count, so a busy minute refuses real voters with 429.
- All voters share one `starts_per_hour` count and one IP hash, so most of them are flagged as sharing an address.
- The Origin check sees `http` and refuses every Start and vote with 403, because the browser's Origin is `https`.

`python -m cfp_voting` turns uvicorn's own proxy handling off, because uvicorn would trust any address.
The app wraps itself in the same middleware with only your addresses trusted.

### config.toml

Every key is optional.
An unknown key stops the app from starting, so a typo is never ignored.

| Key | Default | Meaning |
|---|---|---|
| `opens_at` | blank | When voting opens. Blank keeps voting closed |
| `closes_at` | blank | When voting closes. Blank keeps voting open |
| `super_votes` | 5 | "Can't miss it" votes per voter for talks. At least 1 |
| `stop_every` | 20 | Talks between stopping points |
| `voters_per_ip` | 10 | Voters per IP hash that count normally |
| `delete_ip_hashes_after_days` | 7 | Days after `closes_at` before IP hashes are deleted |
| `votes_per_minute` | 60 | Votes one voter may send each minute |
| `requests_per_minute` | 600 | Requests one IP address may make each minute, not counting static files and `/health` |
| `starts_per_hour` | 60 | New voters one IP address may start each hour |
| `dashboard_failures_per_minute` | 10 | Failed dashboard logins one IP address gets each minute |

A request over a limit gets 429 with a `Retry-After` header in whole seconds.
An API request gets `{"error": "rate_limited"}`, and a page gets a short page that asks the voter to wait.
The limits live in memory, so the app runs as one process and a restart clears the counts.
The app is async and runs on one uvicorn worker, so one process serves many connections at once.
A client that is slow to send its body or slow to read its answer waits in the event loop and holds no database connection.
A burst of voters waits for a database connection when it must, up to 30 seconds, and gets no errors.
Reports render one at a time in a worker thread, so a report in progress does not hold up a voter, and a second report waits for the first.
`/health` opens a session only when address hashes are due for deletion.

Write a time as a TOML date-time with a UTC offset, such as `2027-03-01T09:00:00-06:00`, or as a quoted string.
A time without an offset stops the app from starting, and so does a number or digits-only text, which would otherwise read as a Unix timestamp.
A `closes_at` that is not after `opens_at` stops it too.
Write `""` to leave a time blank.

Save `config.toml` and `talks.json` as UTF-8.
A file in another encoding stops the app from starting, and the error names the file.

Each `[[questions]]` table is a community question with these keys:

| Key | Required | Meaning |
|---|---|---|
| `id` | yes | A unique identifier of letters, digits, hyphens, and underscores, such as `first-timer`. Any other character, a slash or a space for example, stops the app from starting, because the id is part of a web address |
| `text` | yes | The question |
| `detail` | no | Markdown shown under the question, which the voter can hide |

Every voter answers the questions first, in the order they are listed in the file, before the first talk.
A question added during voting is the next card for every voter, including one who had finished the deck.
No key sets when a question appears.
A file from an older version with an `after` key stops the app from starting, and the error names the key, as in `questions, entry 1, after: unknown field; remove it`.

### talks.json

A JSON list of talk objects with these keys:

| Key | Required | Meaning |
|---|---|---|
| `code` | yes | A unique identifier, shown only to organizers |
| `title` | yes | The title on the card |
| `description` | yes | Markdown shown on the card under the title, which the voter can hide. Raw HTML is escaped and images are not shown |
| `withdrawn` | no | `true` takes the talk out of the voting. Defaults to `false` |

Any other key, a `speakers` field for example, stops the app from starting.
The error names the key and the talk's position in the list, and never prints the value.

## Database and Migrations

The app stores voters and votes in one SQLite file, named by `DATABASE_PATH`.
The app talks to it through SQLAlchemy's async engine and the aiosqlite driver.
Every connection uses WAL mode, foreign keys, and a 5 second busy timeout.
A request that writes uses the write pool, which holds one connection, and its transaction starts with `BEGIN IMMEDIATE`, so two requests that read and then write never fail with "database is locked".
A request that only reads uses the read pool, which holds eight connections that are query-only, and its transaction starts with a plain `BEGIN`, so a page that only reads never waits for a writer.
A voter's page also records when the voter was last seen, so it counts as a write.
The migrations, the backup, and the content check use a plain synchronous connection with the same settings.
Times are stored in UTC.
`src/cfp_voting/database.py` is the one place that holds SQL text.

Run `just migrate` to bring the database up to date.
It reads `DATABASE_PATH` from the environment or `.env`, so `IP_HASH_KEY` and `DASHBOARD_PASSWORD` must be set too.

To change the schema:

1. Edit the models under `src/cfp_voting/`.
2. Run `uv run alembic revision --autogenerate -m "Describe the change"`.
3. Read the new file in `src/cfp_voting/migrations/versions/` and fix anything autogenerate got wrong.
4. Run `just migrate` and `just check`.
   A test fails when the migrations and the models disagree.

## Docker

`docker-compose.yml` defines one service, `voting`.
It exposes port 8000 to the reverse proxy and publishes nothing to the host.
The container runs as a non-root user that owns `/data`.
Votes live in the named volume `voting_data`, mounted at `/data`.
`data/anonymized/talks.json` and `data/config.toml` are mounted read-only at `/config/talks.json` and `/config/config.toml`.
The image never holds `data/`, because `.dockerignore` lists it.
On start the container runs `alembic upgrade head`, then the app.
A health check calls `/health` every minute with Python, because the image has no curl.

The `.env` file next to `docker-compose.yml` needs these variables:

| Variable | Needed | Value |
|---|---|---|
| `IP_HASH_KEY` | yes | At least 32 random characters |
| `DASHBOARD_PASSWORD` | yes | The shared dashboard password |
| `LOG_LEVEL` | no | A standard logging level name |

The compose file sets `DATABASE_PATH`, `TALKS_PATH`, `CONFIG_PATH`, and `TRUSTED_PROXIES` (`172.16.0.0/12`) itself.

Run `just smoke` to build the image, start it on the example files with throwaway secrets, wait for `/health`, download the PDF report, and remove the container.
It uses plain `docker` and never touches `data/`.

## Operations

The host is `pytexas@infra.pytx.org` and the folder is `/srv/pytexas/community-cfp-voting`.
The service runs in the shared compose project in `/srv/pytexas`, which the `pytexas/infrastructure` repo owns, so compose commands run from there.
All three are variables at the top of the `justfile`.

- **Change the dates:** edit `opens_at` or `closes_at` in `data/config.toml`, run `just push-data`, and restart the service on the host.
- **Add a question:** add a `[[questions]]` table to `data/config.toml` with a unique `id`, run `just push-data`, and restart.
- **Withdraw a talk:** set `"withdrawn": true` on it in `data/anonymized/talks.json`, run `just push-data`, and restart.
- **Push data:** `just push-data` runs `python -m cfp_voting.content.check` on both files, and only if that passes copies those two files, by name, to the same paths on the host.
  It stops with the problem printed when a file is invalid.
- **Restart:** `just restart` restarts the `voting` service on the host.
  On the host itself, run `just restart voting` in `/srv/pytexas`.
  The app reads both files at start, so a restart is what makes a push take effect.
- **Back up:** `just backup` runs `python -m cfp_voting.backup` in the container, copies the result to `backups/` with a UTC timestamp in its name, and removes it from the host.
  The copy includes rows still in the WAL file and is safe while the app is writing.
  It holds no address hashes, because the privacy note promises they are deleted, and a copy that kept them would break that promise.
  Voter flags stay, so the results are the same.
  If the clean-up fails, no file is left behind.
  It refuses to overwrite a file and exits 1 with a message when the database is missing.
  Run it every day while voting is open.

## Continuous Integration

`.github/workflows/ci.yml` runs on every pull request to `main` and every push to it, with read-only permissions and no secrets.
It installs the WeasyPrint packages, runs `uv sync --dev`, audits the dependencies with `pip-audit`, runs `just assets`, installs Chromium, runs `just check`, and builds the Docker image.
Dependabot opens a weekly pull request for the Python packages and the workflow actions.

## Before Voting Opens

1. Add the community questions to `data/config.toml`.
2. Check that the app sees real visitor addresses.
   Do this before anyone has the link, because it opens voting.
   In `data/config.toml`, set `voters_per_ip = 1` and `opens_at` to a time in the past, then run `just push-data` and restart the service.
   From two networks, such as home Wi-Fi and phone data, open the site, press Start, answer the questions, and Skip the first talk.
   The questions always come first and cannot be skipped.
   A skip leaves every talk's results alone, but those answers count in the question results.
   Open `/dashboard`.
   `Voters` should read 2 and `Shared address` should read 0.
   If `Voters` reads 1 and `Shared address` reads 1, both visitors reached the app as the proxy's address, so fix `TRUSTED_PROXIES` and the proxy and run the check again.
3. Put the real `opens_at`, `closes_at`, and `voters_per_ip` (10 unless you chose another number) back in `data/config.toml`, run `just push-data`, and restart the service.
   Until `opens_at` the app answers Start and votes with 403.
4. The two test voters stay in the database with a skip each (and an answer to every question) and count as two voters in the totals, because the app has no way to remove a voter.
5. Run `just backup` once, and open the saved file to confirm it holds the votes table.
