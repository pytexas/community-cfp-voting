# Plan: Voting App

Builds the `Voting App` item from the Upcoming list in spec.md.
The `Infra Rollout` item is out of scope and gets its own plan.

## Current Status

Nothing is built yet.
todo.md tracks progress, one checkbox per step.

## Architecture Notes

These decisions apply to every step.

- The package is `cfp_voting` under `src/`, grouped by feature: `content`, `abuse`, `voting`, `results`, `dashboard`, `reports`.
- Services are `async def` functions that take a SQLAlchemy `AsyncSession`, loaded content, and the current time as arguments, and never import FastAPI.
- `create_app(settings, clock)` in `src/cfp_voting/app.py` builds the app, so tests control the time.
- Talk codes never reach a voter's browser.
  A voter sees a talk as `t-` plus the first 16 hex characters of an HMAC of its code, and a question as `q-` plus its ID.
- The number of talks a voter has "passed" is the number of active talks they have voted on or skipped.
- The app is async from the socket to the database, so one process serves many connections and a slow client waits in the event loop, not in a thread.
  Routes and dependencies are `async def`, and the database is SQLAlchemy's async engine on the aiosqlite driver.
  A request gets one session and one transaction: a read session for a route that changes nothing, a write session (which begins with `BEGIN IMMEDIATE`) for any route that writes, including a page that only records when the voter was last seen.
  The two kinds have separate connection pools, and the read engine's connections are query-only, so a read route cannot write by accident.
  The pools set what bounds the database work: one write connection, because SQLite has one writer, and eight read connections.
  A request that finds its pool empty waits up to 30 seconds in the event loop, so a burst waits and does not fail.
- WeasyPrint blocks and holds the interpreter, so a report renders in a worker thread, with no database connection held, and one report at a time.
  A report that waits for its turn waits in the event loop.
- The only SQL text allowed is the connection PRAGMAs and `BEGIN IMMEDIATE` in `database.py`; everything else uses the ORM.

## Section 1: Foundation

**Tools:**
- Skills: python:python
- MCPs: none
- Linters: uv run ruff check ., uv run ruff format --check ., uv run mypy .

**Batch:** foundation-a

### Step 1: Scaffold the project (task)

**Batch:** foundation-a

**NOTE**: The repo holds only README.md, LICENSE, .gitignore, spec.md, and the BPE files. `data/` is ignored and holds private exports: never read, copy, or test against anything in it.

```text
1. Scope:
   - Artifact(s): pyproject.toml, uv.lock, .python-version, justfile, .env.example, src/cfp_voting/__init__.py, tests/__init__.py, .gitignore
   - Desired end state: `just check` runs ruff, the format check, mypy, and pytest on an empty package

2. Tooling:
   - Skills: python:python (read references/toolchain.md and paste its config blocks verbatim)
   - MCPs: none
   - External: uv, just

3. Do the work:
   - Write `3.14` to .python-version, so uv does not pick a newer Python
   - Create pyproject.toml from the canonical block: name `cfp-voting`, `requires-python = ">=3.14"`, src layout, hatchling
   - Add dependencies with `uv add`: fastapi, uvicorn, sqlalchemy (with its asyncio extra), aiosqlite, alembic, jinja2, pydantic-settings, python-multipart, markdown-it-py, weasyprint, tzdata
   - Add dev dependencies with `uv add --dev`: ruff, mypy, pytest, pytest-cov, pytest-playwright, httpx2, pypdf
   - Set `artifacts = ["src/cfp_voting/static/generated/**"]` under `[tool.hatch.build.targets.wheel]`, because that folder is gitignored and hatchling would otherwise leave it out
   - Create an empty src/cfp_voting/__init__.py and tests/__init__.py
   - Create the justfile from the canonical block, without `test-all`, plus a `setup` recipe that runs `uv sync` and `uv run playwright install chromium`
   - Create .env.example with IP_HASH_KEY, DASHBOARD_PASSWORD, DATABASE_PATH, TALKS_PATH, CONFIG_PATH, and TRUSTED_PROXIES, using placeholder values only
   - Add `src/cfp_voting/static/generated/`, `*.sqlite3`, and `*.sqlite3-*` to .gitignore
   - Create tests/test_package.py with one test that the installed package version is readable, so pytest has something to collect

4. Verify:
   - `just check`

5. Document:
   - README.md: what the app is, the `just setup` and `just check` commands, and that WeasyPrint needs the system packages libpango-1.0-0, libpangoft2-1.0-0, and libharfbuzz-subset0
```

### Step 2: Fetch frontend assets and add the branding (task)

**Batch:** foundation-a

**NOTE**: No Node and no CDN links in pages. Third-party files are downloaded at build time, checked against a pinned hash, and served by the app.

```text
1. Scope:
   - Artifact(s): scripts/fetch_assets.py, scripts/assets.toml, tests/test_fetch_assets.py, src/cfp_voting/static/pytexas2027_logo.svg, src/cfp_voting/static/app.css, justfile
   - Desired end state: `just assets` fills src/cfp_voting/static/generated/ with alpine.min.js, two Inter font files, and compiled Tailwind CSS

2. Tooling:
   - Skills: python:python (PEP 723 script, argparse, httpx)
   - MCPs: none
   - External: uv, Tailwind standalone CLI

3. Do the work:
   - Create scripts/assets.toml with these pinned files:
     - alpine.min.js: https://cdn.jsdelivr.net/npm/alpinejs@3.17.6/dist/cdn.min.js
       sha256 ec12bbfe1107631b4947819a300ba3a10d648ce440902b66e791f97c044c23fe
     - inter-400.woff2: https://cdn.jsdelivr.net/npm/@fontsource/inter@5.3.2/files/inter-latin-400-normal.woff2
       sha256 8909904ab6c872eb994093482a88a28eca2cd95912d7b6fecd72103b0dc07edc
     - inter-700.woff2: https://cdn.jsdelivr.net/npm/@fontsource/inter@5.3.2/files/inter-latin-700-normal.woff2
       sha256 6f56409fd3d64bb85f7d070bce20749db2d66b6d63cec586cc22d1c761be2491
     - tailwindcss v4.3.5 from https://github.com/tailwindlabs/tailwindcss/releases/download/v4.3.5/, chosen by platform:
       tailwindcss-linux-x64 e47695cee3f0d90623a91f3939b08bdee610eb5ad99340adff9d4145b284d6cc
       tailwindcss-linux-arm64 ffcd0d21dbd7c605dc12743ff0c0b47debc963c86b399674084c1c8f2c96ecad
       tailwindcss-macos-arm64 f3f4f5d1727e2b693b8f1c9a1492b5dd87008c86ea286bee1589cb458e6235fc
   - Write tests/test_fetch_assets.py first, with httpx.MockTransport: a file with the right hash is written, a wrong hash raises and leaves no file behind, and a file already present with the right hash is not downloaded again
   - Write scripts/fetch_assets.py with `--manifest` and `--output-dir` flags; put the Tailwind binary in .tools/ and gitignore that folder
   - Copy the logo from /home/mmegger/Code/PyTexas/2027/docs/assets/images/logos/pytexas2027_logo.svg
   - Create src/cfp_voting/static/app.css: import Tailwind, declare both Inter files with @font-face, and define these colors as theme tokens: peach #FCBB77, orange #F79227, pink #D92849, red #A61E38, sage #879B6B, green #687659, green-dark #4F5A44, cream #FAFAF8, ink #2B2520, night #14100E, and night surface #1F1915
   - Use prefers-color-scheme for dark mode: night background, night surface cards, and cream text
   - Add an `assets` recipe that runs the script and compiles app.css to static/generated/app.css, and have `setup` call it

4. Verify:
   - `just assets && just check`

5. Document:
   - README.md: how to bump a pinned asset and its hash
```

### Step 3: Load and validate talks and config

**Batch:** foundation-b

**NOTE**: This is the guard against loading speaker details, so unknown fields must stop the app.

```text
1. RED: Write loading tests first:
   - Create tests/content/test_service.py, with invented talks written to tmp_path:
     - A valid talks file and config load into models
     - A talk with a `speakers` field raises ContentError that names the field and the talk's position, and does not include the field's value
     - A duplicate talk code and a duplicate question ID each raise ContentError naming the ID
     - A blank `opens_at` or `closes_at` loads as None
     - A time without a UTC offset raises ContentError
     - `closes_at` at or before `opens_at` raises ContentError
     - Missing optional settings get the spec's defaults: super_votes 5, stop_every 20, voters_per_ip 10, delete_ip_hashes_after_days 7, votes_per_minute 60, requests_per_minute 600, starts_per_hour 60, dashboard_failures_per_minute 10
     - An unknown key in config.toml raises ContentError, so a typo is never ignored
   - Create tests/content/test_window.py:
     - Blank opens_at is NOT_OPEN; before opens_at is NOT_OPEN; exactly at opens_at is OPEN
     - Exactly at closes_at is CLOSED; blank closes_at stays OPEN
   - Create tests/content/test_markdown.py:
     - Raw HTML comes out escaped
     - An image does not produce an <img> tag, because it would call another site
     - A link gets rel="noopener noreferrer nofollow" and target="_blank"
     - A javascript: link is not rendered as a link

2. GREEN: Write MINIMAL code to make tests pass:
   - Create src/cfp_voting/content/models.py: pydantic Talk, Question, VotingConfig, Limits, and Content, all with extra="forbid"
   - Create src/cfp_voting/content/exceptions.py: ContentError
   - Create src/cfp_voting/content/service.py: load_content(talks_path, config_path), voting_status(config, now) returning a VotingStatus enum, and render_description(text) with markdown-it-py, html off and the image rule disabled
   - Create src/cfp_voting/settings.py with pydantic-settings: ip_hash_key (at least 32 characters), dashboard_password (not empty), database_path, talks_path, config_path, trusted_proxies, log_level

3. RED: Add an example-file test:
   - tests/content/test_examples.py: config.example.toml and talks.example.json load without error

4. GREEN: Create config.example.toml with every setting and two sample questions, and talks.example.json with 30 invented talks, one withdrawn and one with Markdown in its description

5. REFACTOR: Make every ContentError message say which file, which entry, and what to fix

6. Update README.md with the config settings and both file formats

7. Verify: `just check`
```

### Step 4: Set up the database and migrations

**Batch:** foundation-b

```text
1. RED: Write tests first:
   - Create tests/conftest.py with factory fixtures: a temporary SQLite database, a content factory, a voter factory, and a settable clock
   - Create tests/test_database.py:
     - An aware UTC datetime round-trips as aware UTC, with microseconds
     - Storing a naive datetime raises
     - Two threads that each read and then write the same voter both succeed, with no "database is locked"
     - `alembic upgrade head` on an empty file produces a schema that matches the models
   - Create tests/voting/test_models.py:
     - A second vote for the same voter and card is rejected by the database

2. GREEN: Write MINIMAL code to make tests pass:
   - Create src/cfp_voting/database.py: the declarative Base, a UtcDateTime type, and create_database_engine(path)
   - On connect set isolation_level to None, WAL mode, foreign keys on, and a 5 second busy timeout; on begin, issue BEGIN IMMEDIATE for a writing engine and plain BEGIN for the read engine, whose connections are query-only; comment why this is the one place that uses SQL text
   - Create src/cfp_voting/voting/models.py: Voter (id, token_hash, ip_hash nullable, flag_reason nullable, card_order JSON, position, created_at, last_seen_at) and Vote (id, voter_id, card_kind, card_id, value, created_at, updated_at), with the unique constraint
   - Use enums for card kind (talk, question), vote value (yes, no, super, skip), and flag reason (shared_ip, speed)
   - Create alembic.ini, src/cfp_voting/migrations/env.py, and the first migration, reading the path from Settings

3. REFACTOR: Keep the engine setup in one function that tests and the app both use

4. Document: README.md gets a `just migrate` recipe and how to create a new migration

5. Verify: `just check`
```

## Section 2: Voting Rules

**Tools:**
- Skills: python:python
- MCPs: none
- Linters: uv run ruff check ., uv run ruff format --check ., uv run mypy .

**Batch:** voting-rules-a

### Step 1: Create voters with a balanced card order

**Batch:** voting-rules-a

```text
1. RED: Write tests first in tests/voting/test_voters.py:
   - A new voter's order holds every active talk exactly once and no withdrawn talk
   - Talks with fewer votes come before talks with more
   - Talks with equal votes come out in a different order for different random seeds
   - Skips do not count as votes when ordering
   - The database holds the SHA-256 of the token and never the token
   - Looking up a voter by token returns the voter, and an unknown token returns None
   - A talk added after a voter started is put at the end of their order, and their position does not change
   - A talk that comes back from withdrawn keeps its original place if it was already in the order

2. GREEN: Write MINIMAL code to make tests pass:
   - Create src/cfp_voting/voting/service.py: start_voter(session, content, now, rng) returning the voter and the raw token, and find_voter(session, content, token, now), which also adds missing talks and updates last_seen_at
   - Use secrets.token_urlsafe(32) for the token and take a random.Random for shuffling

3. RED: Add a balance test:
   - Simulate 100 voters doing 25 talks each, 10 at a time, over 171 invented talks with a fixed seed, and assert every talk gets at least 8 votes

4. GREEN: Adjust only if the balance test fails

5. REFACTOR: Count votes per talk in one grouped query

6. Document: docstrings explain why ordering happens once, at Start

7. Verify: `just check`
```

### Step 2: Choose the next card

**Batch:** voting-rules-a

```text
1. RED: Write tests first in tests/voting/test_deck.py:
   - A new voter's first card is the first talk in their order
   - The deck skips withdrawn talks without changing the position
   - A question with after=10 appears after the 10th talk is voted on or skipped, and not before
   - Two questions due together appear in file order
   - A question with after=0 comes first
   - A question added later appears next for a voter already past it
   - A question whose `after` is larger than the number of talks appears after the last talk
   - With every talk and question done, there is no card
   - A finished voter gets a late addition as their next card
   - The public ID of a talk does not contain its code, is stable, and maps back to the talk

2. GREEN: Write MINIMAL code to make tests pass:
   - Create src/cfp_voting/voting/cards.py: public_card_id(kind, card_id, key) and a lookup built once from Content
   - Add deck_state(session, content, voter) to service.py, returning a pydantic DeckState: card, seen_count, super_votes_left, can_undo, at_stop, finished

3. REFACTOR: Keep "which card is next" in one function used by both the page and the API

4. Document: docstrings define "passed" and the order of checks: due question, then next talk, then leftover questions

5. Verify: `just check`
```

### Step 3: Record and change votes

**Batch:** voting-rules-b

```text
1. RED: Write tests first in tests/voting/test_votes.py:
   - Voting on the current talk saves the vote and moves the position past it
   - Voting on a question saves it and leaves the position alone
   - Sending the same vote twice leaves one row and the same position
   - Changing an earlier vote keeps the position and the row's created time, and changes its updated time
   - Voting on a card that is neither current nor already voted on raises CardNotCurrentError and saves nothing
   - A sixth super vote on a talk raises SuperVotesSpentError holding the five current picks, and saves nothing
   - Changing a pick from super to yes frees one
   - Re-sending an existing super vote at the limit is accepted
   - Super on a question never counts toward the limit
   - A super vote on a talk that was later withdrawn is returned
   - at_stop is true right after the 20th and 40th talk, false after a question, and false when the deck is finished
   - If saving fails partway, neither the vote nor the position changes

2. GREEN: Write MINIMAL code to make tests pass:
   - Create src/cfp_voting/voting/exceptions.py: CardNotCurrentError and SuperVotesSpentError
   - Add record_vote(session, content, voter, card_id, value, now) to service.py, returning the new DeckState

3. REFACTOR: Put the super vote count in one query that uses active talks only

4. Document: docstrings list every error raised

5. Verify: `just check`
```

### Step 4: Undo votes and list them for review

**Batch:** voting-rules-b

```text
1. RED: Write tests first in tests/voting/test_undo.py:
   - Undo removes the newest vote and brings that talk back as the current card
   - Undo of a skip and undo of a question both work
   - Undo can be repeated back to the first card, and then changes nothing
   - A vote changed on the review page does not become the newest
   - Undo passes over votes on talks that are now withdrawn
   - Undo of a super vote returns it
   Then in tests/voting/test_review.py:
   - Every card the voter has seen is listed in the order first voted on
   - Filtering by yes, no, super, and skip returns only those
   - Withdrawn talks and questions removed from the config are left out

2. GREEN: Write MINIMAL code to make tests pass:
   - Add undo_last_vote(session, content, voter) and list_votes(session, content, voter, value=None) to service.py

3. REFACTOR: If service.py has outgrown one readable file, split it into a subpackage by job: voters, deck, votes

4. Document: docstrings explain that "newest" means first cast, not last changed

5. Verify: `just check`
```

## Section 3: Abuse Controls

**Tools:**
- Skills: python:python
- MCPs: none
- Linters: uv run ruff check ., uv run ruff format --check ., uv run mypy .

**Batch:** abuse-controls

### Step 1: Hash addresses and flag voters

```text
1. RED: Write tests first:
   - Create tests/abuse/test_addresses.py:
     - The same address and key give the same hash, and a different key gives a different one
     - Two IPv6 addresses in one /64 share a hash, and addresses in different /64s do not
     - An IPv4-mapped IPv6 address hashes the same as its IPv4 address
     - The hash does not contain the address
   - Create tests/abuse/test_flags.py:
     - The first 10 voters on an address are not flagged, and the 11th is flagged shared_ip
     - Voters on other addresses are unaffected
     - 20 cards with a median gap of 0.5 seconds flags the voter for speed
     - 19 cards at that speed does not
     - 20 cards at 2 seconds does not, even with one long break
     - A flag is never removed or replaced by a later one
   - Extend tests/voting/test_voters.py: start_voter stores the address hash and the flag

2. GREEN: Write MINIMAL code to make tests pass:
   - Create src/cfp_voting/abuse/service.py: hash_address(address, key), shared_ip_flag(session, ip_hash, limit), and speed_flag(vote_times)
   - Pass the IP hash into start_voter, and call speed_flag from record_vote using the votes' created times

3. REFACTOR: Keep speed_flag a pure function of a list of times

4. Document: docstrings say what each flag means and that flagged voters can still vote

5. Verify: `just check`
```

### Step 2: Limit request rates

```text
1. RED: Write tests first in tests/abuse/test_limiter.py, with the clock passed in:
   - The Nth request in a window is allowed and the next is refused
   - A refusal returns the whole seconds until the next request would be allowed
   - Requests are allowed again once the window slides past the old ones
   - Separate keys have separate counts
   - A refused request does not push the wait further out
   - Keys with nothing recent are dropped, so memory does not grow forever
   - 50 threads sharing one key never get more than the limit

2. GREEN: Write MINIMAL code to make tests pass:
   - Create src/cfp_voting/abuse/limiter.py: SlidingWindowLimiter(limit, window) with check(key, now) returning the wait or None, guarded by a lock

3. REFACTOR: Use a deque per key

4. Document: the docstring says counts live in memory, so the app must run as one process and a restart clears them

5. Verify: `just check`
```

### Step 3: Delete address hashes after voting

```text
1. RED: Write tests first in tests/abuse/test_retention.py:
   - Nothing is deleted before closes_at plus 7 days
   - At that moment every IP hash becomes empty
   - Flags, votes, and voters stay
   - Nothing is deleted when closes_at is blank
   - Running it twice is harmless
   - The second run changes no rows

2. GREEN: Write MINIMAL code to make tests pass:
   - Add delete_expired_ip_hashes(session, config, now) to src/cfp_voting/abuse/service.py, returning the number cleared

3. REFACTOR: Log the count only when it is above zero, and never log a hash

4. Document: the docstring points to the privacy note that promises this

5. Verify: `just check`
```

## Section 4: Voter Web App

**Tools:**
- Skills: python:python
- MCPs: none
- Linters: uv run ruff check ., uv run ruff format --check ., uv run mypy .

**Batch:** voter-web-a

### Step 1: Build the app, Start, and the voting window pages

**Batch:** voter-web-a

```text
1. RED: Write tests first in tests/voting/test_pages.py, using TestClient with base_url="https://testserver" so Secure cookies work:
   - GET / with no cookie shows the start page, sets no cookie, and creates no voter
   - POST /start creates one voter, sets the cookie, and redirects to /vote
   - The cookie is HttpOnly, Secure, and SameSite=Lax
   - It expires 30 days after closes_at, or in 180 days when closes_at is blank
   - POST /start with a valid cookie creates no second voter
   - POST /start without an Origin header, or from another site, returns 403
   - GET / with a valid cookie redirects to /vote, and GET /vote without one redirects to /
   - Before opening, / and /vote say voting is not open yet and show the opening time in US Central time
   - After closing, /, /vote, and /review say "Voting has closed, thank you"
   - POST /start outside the window returns 403
   - GET /health returns 200 and clears IP hashes that are due
   - The app refuses to start when the talks file is invalid

2. GREEN: Write MINIMAL code to make tests pass:
   - Create src/cfp_voting/app.py: create_app(settings, clock), which loads content, builds the engine, and adds the routers and static files
   - Create src/cfp_voting/dependencies.py: session, content, settings, current time, current voter, require_same_origin, and require_open
   - Create src/cfp_voting/voting/router.py and the templates base.html, start.html, not_open.html, closed.html, and vote.html (a placeholder until Section 5)
   - Create src/cfp_voting/__main__.py: run uvicorn with one worker and access_log=False
   - Turn off FastAPI's docs and OpenAPI routes

3. REFACTOR: Keep handlers thin; anything with a rule in it belongs in a service

4. Document: README.md gets a `just dev` recipe that runs on the example files, with voting open

5. Verify: `just check`, then `just dev` and load the start page
```

### Step 2: Add the voting API

**Batch:** voter-web-a

```text
1. RED: Write tests first in tests/voting/test_api.py:
   - GET /api/deck returns the current card, the counts, and no talk code anywhere in the body
   - PUT /api/votes/{card_id} saves the vote and returns the next state
   - Repeating the same PUT returns the same state
   - An unknown card ID returns 404, and an invalid value returns 422
   - A card that is not current returns 409 with error "card_not_current" and the current state
   - A sixth super vote returns 409 with error "super_votes_spent" and the picks' IDs and titles
   - POST /api/undo returns the previous card
   - Every route returns 401 without a valid cookie, and 403 outside the window or from another site
   - Voting refreshes the cookie's expiry
   - A description is returned as safe HTML

2. GREEN: Write MINIMAL code to make tests pass:
   - Create src/cfp_voting/voting/schemas.py with the request and response models, separate from DeckState
   - Add the routes to src/cfp_voting/voting/router.py

3. REFACTOR: Map service errors to responses in one place

4. Document: docstrings on each route list its status codes

5. Verify: `just check`
```

### Step 3: Apply the limits to requests

**Batch:** voter-web-b

```text
1. RED: Write tests first in tests/abuse/test_requests.py:
   - The 61st vote in a minute from one voter returns 429 with Retry-After and saves nothing
   - The 601st request in a minute from one address returns 429
   - The 61st Start in an hour from one address returns 429 and creates no voter
   - Static files and /health do not count
   - X-Forwarded-For is used when the request comes from a trusted proxy, and ignored otherwise
   - With several forwarded addresses, the one added by the trusted proxy is used
   - The 11th voter on one address gets the same response as the first, and is flagged in the database
   - After a full vote, undo, and rate limit run, neither the captured logs nor the database file contain the client's address

2. GREEN: Write MINIMAL code to make tests pass:
   - Wrap the app in uvicorn's ProxyHeadersMiddleware inside create_app, with trusted_hosts from settings, and leave uvicorn's own proxy handling off
   - Add middleware for the per-address limit, and dependencies for the vote and Start limits

3. REFACTOR: Hash the address once per request and reuse it

4. Document: README.md explains TRUSTED_PROXIES and what goes wrong when it is missing

5. Verify: `just check`
```

### Step 4: Add the review page and privacy note

**Batch:** voter-web-b

```text
1. RED: Write tests first:
   - In tests/voting/test_pages.py:
     - /review lists the voter's votes with a control to change each one
     - /review?value=super shows only those
     - An unknown filter returns 422
     - /review for a voter with no votes says so and links back to voting
   - In tests/test_privacy.py:
     - /privacy works before, during, and after voting, without a cookie
     - It names the configured number of days before IP hashes are deleted
     - It links to https://github.com/pytexas/community-cfp-voting
     - Every public page links to /privacy
   - In tests/test_no_leaks.py:
     - Walk every public page and API response, and assert no talk code and no results appear
     - Assert that no page's src, href to a stylesheet, or script points to another site

2. GREEN: Write MINIMAL code to make tests pass:
   - Add /review and /privacy routes, and the templates review.html and privacy.html
   - Write the privacy note in plain language: the random ID, the votes, the scrambled address and when it is deleted, that names were removed but a project may still be recognizable, and that results are one data point
   - Put the privacy link in the footer of base.html

3. REFACTOR: Show votes with the same labels as the deck, defined once

4. Document: none

5. Verify: `just check`
```

## Section 5: Voter Interface

**Tools:**
- Skills: python:python, frontend-design:frontend-design
- MCPs: none
- Linters: uv run ruff check ., uv run ruff format --check ., uv run mypy .

**Batch:** voter-interface-a

### Step 1: Build the card deck with buttons and keys

**Batch:** voter-interface-a

**NOTE**: Build the full experience without swiping first. Swiping is added on top in the next step, so every action is guaranteed to have a button.

```text
1. RED: Write browser tests first:
   - Create tests/browser/conftest.py: run the real app in a thread on localhost with invented talks, and a 390 by 844 touch viewport
   - Create tests/browser/test_deck.py:
     - Start leads to the first card in one tap, showing the title and "Would you go to this talk?" but not the description
     - Tapping the card shows the description, and tapping again hides it
     - "I'd go", "Not for me", "Can't miss it", Skip, and Undo each do their job by button
     - Right, left, and up arrows, S, and U do the same, and do nothing while a dialog is open
     - A question card is labeled "Question from the organizers" and offers Yes, No, and Super yes
     - A question card has no Skip button, the S key does nothing on it, and the next talk appears only after an answer
     - The header shows how many talks were voted on, and the button shows how many "Can't miss it" votes are left
     - Reloading the page returns to the same card
     - After a vote, keyboard focus moves to the new card and a live region announces its title
     - Every control has an accessible name, and can be reached with Tab
     - Nothing scrolls sideways at 320 pixels wide

2. GREEN: Write MINIMAL code to make tests pass:
   - Create src/cfp_voting/static/deck.js: an Alpine component that loads /api/deck, shows the card, and sends votes
   - Build vote.html and style the start, window, review, and privacy pages with the PyTexas 2027 tokens from app.css
   - Talk cards are cream with large dark green type, and question cards are sage
   - Keep at least 44 by 44 pixels for every tap target

3. RED: Add a contrast test:
   - tests/browser/test_contrast.py: text on every page meets a 4.5 to 1 contrast ratio in light and dark mode, computed from the rendered colors

4. GREEN: Adjust the color pairs that fail, keeping the palette

5. REFACTOR: Keep deck.js free of voting rules; the server decides what comes next

6. Document: README.md says how to run the browser tests alone

7. Verify: `just check`
```

### Step 2: Add swiping

**Batch:** voter-interface-b

```text
1. RED: Write browser tests first in tests/browser/test_swipe.py, using real pointer events:
   - Dragging right, left, and up past the threshold records "I'd go", "Not for me", and "Can't miss it"
   - Releasing before the threshold returns the card and records nothing
   - While dragging, the card shows the label it would record
   - A mostly diagonal drag uses the larger direction
   - Dragging down records nothing
   - With the description open, an upward drag scrolls and records nothing, while left and right still vote
   - A tap still expands the card
   - A second finger cancels the drag
   - With reduced motion set, voting works and the card does not fly or tilt

2. GREEN: Write MINIMAL code to make tests pass:
   - Add pointer handling to static/deck.js: tilt with the drag, a threshold of 100 pixels or a quarter of the card's width, whichever is smaller, and pointer capture
   - Set touch-action to none on a closed card and pan-y on an open one
   - Use green for "I'd go", grey for "Not for me", and orange for "Can't miss it"

3. REFACTOR: Swipes, buttons, and keys all call the same function

4. Document: none

5. Verify: `just check`
```

### Step 3: Handle running out, stopping points, and bad connections

**Batch:** voter-interface-b

```text
1. RED: Write browser tests first in tests/browser/test_flow.py:
   - A sixth "Can't miss it" opens a dialog with the five picks
   - Choosing a pick turns that one into "I'd go" and records the new one
   - "Vote I'd go instead" records a yes, and closing the dialog records nothing and keeps the card
   - The dialog traps focus, and Escape closes it
   - After the 20th talk a stopping point thanks the voter, says they can come back on this device, and never mentions unused "Can't miss it" votes
   - "Keep going" shows the next card, and "I'm done" shows a goodbye with a link to the review page
   - After the last card, a thank-you page links to the review page
   - When a vote fails, the app says it is retrying, sends it again, and saves exactly one vote
   - No second vote is sent while the first is still unsaved
   - On 429 it shows "Slow down a second" and waits for Retry-After
   - On "card_not_current", as with a second tab, it moves to the current card without an error
   - If voting closes mid-session, it shows the closed page
   - Changing a vote on the review page works, including the sixth "Can't miss it" dialog

2. GREEN: Write MINIMAL code to make tests pass:
   - Add the dialog, the stopping point, the thank-you page, and one-at-a-time sending with growing waits between retries to static/deck.js and the templates

3. REFACTOR: Share the dialog between the deck and the review page

4. Document: none

5. Verify: `just check`
```

## Section 6: Results and Dashboard

**Tools:**
- Skills: python:python
- MCPs: none
- Linters: uv run ruff check ., uv run ruff format --check ., uv run mypy .

**Batch:** results-dashboard-a

### Step 1: Calculate the results

**Batch:** results-dashboard-a

```text
1. RED: Write tests first in tests/results/test_service.py:
   - The Wilson lower bound matches hand-checked values for 0 of 0, 3 of 3, 40 of 45, and 0 of 10
   - 40 of 45 ranks above 3 of 3
   - Super counts as a yes, and skips are left out of the share
   - Ties go to more super votes, then more votes, then talk code
   - Talks with no votes come last, and withdrawn talks are missing
   - Flagged voters are left out by default and counted when asked for
   - The number of flagged voters is reported either way, split by reason
   - Totals cover voters who cast at least one vote or skip, votes, votes per talk, and the five least-voted talks
   - Question results count yes, no, and super, and list a question with no answers as zeros

2. GREEN: Write MINIMAL code to make tests pass:
   - Create src/cfp_voting/results/models.py: pydantic TalkResult, QuestionResult, Totals, and Results
   - Create src/cfp_voting/results/service.py: wilson_lower_bound(yes, total) and calculate_results(session, content, include_flagged)

3. REFACTOR: Get all counts from one grouped query

4. Document: the docstring explains the ranking in plain words, for reuse in the PDF

5. Verify: `just check`
```

### Step 2: Build the dashboard

**Batch:** results-dashboard-a

```text
1. RED: Write tests first in tests/dashboard/test_pages.py:
   - /dashboard without a password, or with a wrong one, returns 401 with a Basic challenge
   - The right password works with any username
   - The 11th wrong password in a minute from one address returns 429, and a correct one in between does not count as a failure
   - The page shows the totals, the ranked table with codes, and the question results
   - ?include_flagged=true changes the numbers, and the page says which view is shown
   - Each column sorts both ways, and an unknown sort column returns 422
   - The dashboard works before voting opens and after it closes
   - Responses carry Cache-Control: no-store

2. GREEN: Write MINIMAL code to make tests pass:
   - Create src/cfp_voting/dashboard/auth.py: HTTP Basic, secrets.compare_digest on encoded bytes, and the failure limiter
   - Create src/cfp_voting/dashboard/router.py and templates/dashboard.html

3. REFACTOR: Apply the password check to the whole router, so a new route cannot miss it

4. Document: README.md says how to open the dashboard and change the password

5. Verify: `just check`
```

### Step 3: Group similar talks

**Batch:** results-dashboard-b

```text
1. RED: Write tests first in tests/dashboard/test_groups.py:
   - Creating a group with a name and two talks shows them side by side with their results
   - A group can be renamed, have its talks changed, and be deleted
   - Adding a talk that is in another group is refused with a message naming that group
   - A blank name, an unknown talk, and a group with fewer than two talks are each refused with a message
   - Grouping changes no vote and no rank
   - A withdrawn talk in a group is hidden, and the group stays
   - Every change returns 401 without the password, and 403 from another site

2. GREEN: Write MINIMAL code to make tests pass:
   - Create src/cfp_voting/dashboard/models.py: TalkGroup and TalkGroupMember, with talk code unique
   - Add a migration
   - Create src/cfp_voting/dashboard/service.py and add the form routes and template section

3. REFACTOR: Reuse calculate_results for the side by side view

4. Document: none

5. Verify: `just check`
```

### Step 4: Export the results as CSV

**Batch:** results-dashboard-b

```text
1. RED: Write tests first in tests/dashboard/test_csv.py:
   - /dashboard/results.csv needs the password
   - It has one row per active talk in rank order, with the same numbers as the dashboard
   - It follows include_flagged
   - Its columns are exactly: rank, code, title, cant_miss_it, would_go, not_for_me, skipped, share, score
   - A title with commas, quotes, and non-English letters reads back correctly
   - A title starting with =, +, -, or @ is written so a spreadsheet does not run it as a formula

2. GREEN: Write MINIMAL code to make tests pass:
   - Add the route and use the csv module

3. REFACTOR: none expected

4. Document: README.md notes that the CSV can be matched to committee scores by code

5. Verify: `just check`
```

## Section 7: PDF Report

**Tools:**
- Skills: python:python, frontend-design:frontend-design
- MCPs: none
- Linters: uv run ruff check ., uv run ruff format --check ., uv run mypy .

**Batch:** pdf-report

### Step 1: Create the report template

**NOTE**: WeasyPrint has no type information. Use one ignore comment on its import, with the reason beside it.

```text
1. RED: Write tests first in tests/reports/test_service.py, reading the PDF back with pypdf:
   - The sections appear in this order: Summary, Top 25, Community Questions, Full Ranking, How to Read This
   - The summary shows the generated time, the voting dates, whether flagged voters are included, voters, votes, votes per talk, and the number of flagged voters
   - A blank opening or closing date reads "Not set"
   - With no questions, the section says "No community questions were asked."
   - With no votes, every section still appears
   - With fewer than 25 talks, the top list holds them all
   - Two reports from the same results and time have identical text
   - The full ranking's table heading appears on every page it covers, and every page is numbered
   - A 110 character title is shown in full
   - Rendering makes no network request

2. GREEN: Write MINIMAL code to make tests pass:
   - Create src/cfp_voting/reports/templates/report.html and report.css: Letter size, the Inter files from static/generated, the PyTexas 2027 logo and colors, and the heading "Community Voting Results: PyTexas 2027"
   - Create src/cfp_voting/reports/service.py: render_report(results, config, generated_at) returning bytes, with a url_fetcher that only allows packaged files

3. REFACTOR: Take the ranking explanation from one place, shared with the dashboard

4. Document: README.md says which file to edit to change the report

5. Verify: `just check`, then render a report from the example data and look at every page
```

### Step 2: Download the report from the dashboard

```text
1. RED: Write tests first in tests/reports/test_download.py:
   - /dashboard/report.pdf needs the password
   - It returns a PDF named community-voting-results-YYYY-MM-DD.pdf, dated in US Central time
   - It follows include_flagged, and the dashboard's button keeps the current choice
   - The dashboard, the CSV, and the PDF show the same numbers for the same data
   - A vote can be saved while a report is being made

2. GREEN: Write MINIMAL code to make tests pass:
   - Add the route and the button, and close the database session before rendering

3. REFACTOR: none expected

4. Document: none

5. Verify: `just check`
```

## Section 8: Packaging and Operations

**Tools:**
- Skills: python:python
- MCPs: none
- Linters: uv run ruff check ., uv run ruff format --check ., uv run mypy .

**Batch:** operations-a

### Step 1: Build the Docker image (task)

**Batch:** operations-a

**NOTE**: `data/` holds speaker details. It must be in .dockerignore before the first build, because the builder stage copies the whole folder.

```text
1. Scope:
   - Artifact(s): .dockerignore, Dockerfile, docker-compose.yml, justfile
   - Desired end state: `docker compose up --build` serves the app with its data on a named volume

2. Tooling:
   - Skills: python:python (references/toolchain.md, canonical Dockerfile)
   - MCPs: none
   - External: docker

3. Do the work:
   - Create .dockerignore first, with data/, .env, .git/, .ai-sessions/, .venv/, .tools/, tests/, and *.sqlite3*
   - Create the Dockerfile from the canonical block on Python 3.14, running the asset script and the Tailwind build in the builder stage
   - In the runtime stage install libpango-1.0-0, libpangoft2-1.0-0, and libharfbuzz-subset0, and run as a non-root user that owns /data
   - Start with a command that runs the migrations, then the app
   - Create docker-compose.yml with one service named `voting`: `expose` port 8000 with no published port, env_file .env, TRUSTED_PROXIES set to 172.16.0.0/12, a named volume voting_data at /data, ./data/anonymized/talks.json and ./data/config.toml mounted read-only, restart unless-stopped, and a health check on /health every minute that uses Python, since the slim image has no curl
   - Add a `just smoke` recipe that builds the image, runs it on the example files, waits for /health, downloads a PDF with the dashboard password, and stops the container

4. Verify:
   - `just smoke`
   - `docker run --rm --entrypoint sh <image> -c 'find / -name "*submissions*" -o -name "committee-scores*" 2>/dev/null'` prints nothing

5. Document:
   - README.md: the service name, the volume, and the variables .env needs
```

### Step 2: Copy data up and back up votes

**Batch:** operations-a

```text
1. RED: Write tests first:
   - Create tests/test_backup.py:
     - A backup of a database with an open writer is complete and passes SQLite's integrity check
     - It includes rows that are still in the WAL file
     - An existing output file is refused, not overwritten
     - A missing database returns a nonzero exit code with a clear message
   - Create tests/content/test_check.py:
     - The check command exits 0 on valid files
     - It exits 1 and prints the problem on invalid ones

2. GREEN: Write MINIMAL code to make tests pass:
   - Create src/cfp_voting/backup.py: argparse with --database and --output, using the sqlite3 backup API
   - Create src/cfp_voting/content/check.py: argparse with --talks and --config, calling load_content

3. Wire up the justfile, with the host `pytexas@infra.pytx.org` and the folder `/srv/pytexas/community-cfp-voting` as variables:
   - `just push-data`: run the check on data/anonymized/talks.json and data/config.toml, and only then copy those two files by name to the same paths on the host; never use a wildcard or copy a folder
   - `just backup`: run the backup in the container, copy it out with a timestamp to the local backups/ folder, and remove the copy on the host
   - Add backups/ to .gitignore and .dockerignore

4. REFACTOR: none expected

5. Document: README.md gets an operations section: changing the dates, adding a question, withdrawing a talk, pushing data, restarting, and backing up daily while voting is open

6. Verify: `just check`, and `just --dry-run push-data` shows exactly two files. Do not run either recipe against the real host.
```

### Step 3: Add continuous integration (task)

**Batch:** operations-b

```text
1. Scope:
   - Artifact(s): .github/workflows/ci.yml, .github/dependabot.yml, pyproject.toml, uv.lock, justfile, tests/browser/conftest.py
   - Desired end state: every pull request runs the same checks as `just check`, and builds the image; the browser tests run in parallel locally and in CI

2. Tooling:
   - Skills: python:python (references/toolchain.md, Application CI and Security)
   - MCPs: none
   - External: GitHub Actions

3. Do the work:
   - Run the browser tests in parallel, as the owner asked, before writing the workflow:
     - Add pytest-xdist with `uv add --dev`, and have the `check` recipe run the tests with a fixed number of workers that suits a 4 core laptop
     - Give each worker its own server port, database, and temporary folder, and compile app.css only once for all of them
     - Run the full suite 5 times in parallel, and write the time before and after in the commit body
     - If a timing test fails under load, use fewer workers or keep those tests on one worker; never add sleeps or retries, and never skip a test
   - Create ci.yml from the canonical application workflow, adding the WeasyPrint system packages, `just assets`, and `uv run playwright install --with-deps chromium`
   - Add the pip-audit step and the docker build
   - Create dependabot.yml from the canonical block

4. Verify:
   - `uv run --with pyyaml python -c "import pathlib, yaml; [yaml.safe_load(path.read_text()) for path in pathlib.Path('.github').rglob('*.yml')]"`
   - The workflow passes on the pull request

5. Document:
   - none
```

### Step 4: Check the whole app against the spec (task)

**Batch:** operations-b

```text
1. Scope:
   - Artifact(s): README.md, and fixes for anything found
   - Desired end state: every Success Criterion in spec.md is met, with evidence

2. Tooling:
   - Skills: python:python
   - MCPs: none
   - External: docker, Playwright

3. Do the work:
   - Run `just check` and `just smoke`
   - Go through every `Planned (Voting App)` sentence in spec.md, and name the test or file that covers it; write a failing test and a fix for any gap
   - Take screenshots of the start page, a talk, an open talk, a question, a stopping point, the swap dialog, the review page, and the dashboard at 390 by 844, in light and dark mode, and fix anything cut off or hard to read
   - Search the committed files for real talk titles or codes without printing them: compare against data/anonymized/talks.json in a script that reports only a count, which must be 0

4. Verify:
   - `just check && just smoke`

5. Document:
   - README.md: a short "before voting opens" list: set the dates, add the questions, push the data, confirm the app sees real visitor addresses, and take a first backup
```

## Implementation Guidelines

- Write the failing test first in every Feature step, and run `just check` after every change.
- Never open, copy, print, or test against files in `data/`. The leak count in the last step is the only exception.
- Invented talks only in tests, examples, screenshots, and commit messages.
- Test this app's rules, not FastAPI, SQLAlchemy, Alpine, or WeasyPrint.
- Commit to a feature branch and never to main. Sign commits, and add no attribution lines.
- `.ai-sessions/` is ignored except for decisions.md, so session summaries are never committed.
- No step adds anything listed under Non-goals or Deferred in spec.md.

## Success Metrics

- `just check` passes, including the browser tests.
- `just smoke` passes: the image builds, serves the app, and makes a PDF.
- Every `Planned (Voting App)` sentence in spec.md has a test or a file that covers it.
- No public page or response contains a talk code, a result, or a request to another site.
- With 100 simulated voters doing 25 talks each, every talk gets at least 8 votes.
