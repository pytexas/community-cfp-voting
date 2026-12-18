# Community CFP Voting

## Starting context

> It was built by an organizer and has like 0 features. It's just one vote for the entire list. It's not what I wanted

This is the owner's account of the earlier voting app, in answer to "What happened with the original?" [D-0018].

## Project overview

A mobile-first web app where the PyTexas community swipes on anonymized talk proposals [D-0001].
Organizers use the results to take the community's temperature, as one data point in talk selection and never the deciding one [D-0022].

The first use is PyTexas 2027, with 171 conference talks [D-0002].
Voters arrive from Discord and the mailing list, mostly on phones, and most will stop long before the last card [D-0009].
When the spec is silent, prefer whatever gets a voter to the next card faster, and store less about them.

## Invariants

- Python: per the `python:python` skill [D-0038].
- Stack: Python 3.14, FastAPI, uvicorn, SQLAlchemy, alembic, SQLite, Jinja2, Tailwind standalone CLI, Alpine.js, WeasyPrint, uv, and just [D-0014].
- No Node, and no second datastore [D-0036].
- Only `talks.json` and `config.toml` are ever copied to the server; nothing else in `data/` leaves the operator's machine [D-0036].
- No speaker detail appears on any page, API response, export, or log line [D-0036].
- Talk data and secrets are never committed, because this repo is public; tests use invented talks [D-0036].
- No analytics, trackers, or third-party requests from any page; scripts, styles, and fonts are served by the app [D-0036].
- Raw IP addresses are never stored or logged [D-0036].
- The app runs as one process, because the rate limits live in memory.

## Available tooling

Tools the `bpe:validator` agent should consult when reviewing diffs in `/bpe:goal` runs [D-0035].

**MCPs:**

**Skills:**
- python:python
- frontend-design:frontend-design

**Verification command:** just check

**Notes:** Focus on three things: anything that could expose speaker details or an IP address, vote and position changes that are not in one transaction, and swipe behavior that lacks a matching button.

## Roadmap / phase log

**Shipped:**
- none yet

**Upcoming:**
- Voting App
- Infra Rollout

**Deferred:**
- Continuous backups: revisit if the app is used every year.
- Voting on tutorials or summit proposals: only if organizers ask for it.
- Separate organizer logins: revisit if the shared password becomes a problem.
- Other question types such as free text or ratings: revisit when a question needs one.

## Goals

Goals describes the project as it behaves today.
A sentence that starts with `Planned (ITEM):` is not built yet and belongs to that item under Upcoming.
A sentence that starts with `Known gap:` marks a place where the code or docs fall short.
The owner's answers are in `.ai-sessions/decisions.md`, cited here by ID.

### Feature Status

| Feature | State | Open Work | Docs | Code |
|---|---|---|---|---|
| Voting Deck | Not built | Voting App | none | none |
| Card Order | Not built | Voting App | none | none |
| Review My Votes | Not built | Voting App | none | none |
| Community Questions | Not built | Voting App | none | none |
| Voting Window | Not built | Voting App | none | none |
| Privacy Note | Not built | Voting App | none | none |
| Abuse Controls | Not built | Voting App | none | none |
| Organizer Dashboard | Not built | Voting App | none | none |
| PDF Report | Not built | Voting App | none | none |
| Configuration | Not built | Voting App | none | none |
| Deployment | Not built | Voting App, Infra Rollout | none | none |

### Rules Every Feature Follows

- Planned (Voting App): A talk is shown as its title and description only, and its code appears only to organizers [D-0012].
- Planned (Voting App): Everything a swipe does has a button, and every action works by keyboard and with a screen reader [D-0004].
- Planned (Voting App): A vote and the position change it causes are saved in one transaction.
- Planned (Voting App): Pages use the PyTexas 2027 logo and colors, copied into this repo, and follow the device's light or dark setting [D-0032].
- Planned (Voting App): Descriptions are rendered from Markdown with raw HTML turned off.
- Planned (Voting App): Times are stored in UTC and shown in US Central time.

### Voting Deck

- Planned (Voting App): The start page explains the swipes and has a Start button, which creates the voter and shows the first card.
- Planned (Voting App): A returning voter skips the start page and resumes at their saved position [D-0005].
- Planned (Voting App): A talk card asks "Would you go to this talk?" and shows the title with the description open below it, which the voter can hide and show again [D-0024].
- Planned (Voting App): Right is "I'd go", left is "Not for me", and up is "Can't miss it", by swipe, button, or arrow key [D-0024].
- Planned (Voting App): While dragging, the card tilts and shows the label it will record.
- Planned (Voting App): A long description scrolls inside the card, so a swipe up that starts on text with more to read scrolls it and never votes, a swipe up from anywhere else on the card votes "Can't miss it", and the page itself scrolls, with up no longer voting, only when the card cannot fit on screen.
- Planned (Voting App): Skip records a skip and moves on; it has a button and the S key, and no swipe [D-0039].
- Planned (Voting App): Undo removes the most recent vote or skip and brings that card back; it can be repeated, and has a button and the U key [D-0039].
- Planned (Voting App): Each voter has 5 "Can't miss it" votes for talks, set by `super_votes`, and the button always shows how many are left [D-0025].
- Planned (Voting App): Using one more than the limit shows the voter's current picks, and offers to replace one or vote "I'd go" instead [D-0025].
- Planned (Voting App): The server enforces the limit and answers an extra "Can't miss it" with 409 and the current picks.
- Planned (Voting App): After every 20 talks, set by `stop_every`, a stopping point thanks the voter, offers "Keep going" and "I'm done", and says they can come back on the same device [D-0020].
- Planned (Voting App): Stopping points never mention unused "Can't miss it" votes [D-0025].
- Planned (Voting App): After the last card, a thank-you page links to Review My Votes.
- Planned (Voting App): A vote that fails to save is retried until it succeeds, and the next vote waits for it, so votes are never lost or sent in a burst.
- Planned (Voting App): Sending the same vote twice has the same result as sending it once.

### Card Order

- Planned (Voting App): Each voter gets one list of every active talk, created at Start and stored with them [D-0005].
- Planned (Voting App): The list puts talks with the fewest votes first and shuffles ties [D-0039].
- Planned (Voting App): The saved position is an index into that list, and nothing reorders the list afterward [D-0005].
- Planned (Voting App): A talk marked `withdrawn` in `talks.json` is passed over in every list without shifting positions [D-0029].
- Planned (Voting App): A withdrawn talk leaves the rankings and returns any "Can't miss it" spent on it, and its votes stay in the database [D-0029].
- Planned (Voting App): A talk added to `talks.json` goes to the end of existing voters' lists, and a voter who had finished sees it on their next visit [D-0029].
- Planned (Voting App): Editing a talk's title or description keeps its votes [D-0029].
- Planned (Voting App): Talk list changes take effect on restart, and there is no dashboard control for them [D-0029].

### Review My Votes

- Planned (Voting App): A page lists every talk and question the voter has seen, filtered by each vote and by skipped [D-0006].
- Planned (Voting App): The voter can change any vote, including a skip, until voting closes [D-0006].
- Planned (Voting App): Changing a vote does not move the voter's position.
- Planned (Voting App): The "Can't miss it" limit applies here too.

### Community Questions

- Planned (Voting App): Questions are cards in the same deck, in sage and labeled "Question from the organizers" [D-0032].
- Planned (Voting App): They are answered Yes, No, or Super yes, with the same swipes, buttons, and keys as talks [D-0011].
- Planned (Voting App): A question is required: it has no Skip, the server refuses a skip on one, and the next card waits for an answer [D-0040].
- Planned (Voting App): They come from `config.toml`, with no limit on how many [D-0011].
- Planned (Voting App): Questions always come first: a voter answers every unanswered question, in file order, before the next talk [D-0039].
- Planned (Voting App): A question added during voting is the next card on any voter's next request, even for a voter who had finished the deck.
- Planned (Voting App): A `config.toml` that still gives a question an `after` value is refused at start, and the error names the key.
- Planned (Voting App): Super yes on a question does not use up a "Can't miss it".
- Planned (Voting App): Questions do not count toward stopping points.

### Voting Window

- Planned (Voting App): `opens_at` and `closes_at` come from the config and either may be blank [D-0008].
- Planned (Voting App): With `opens_at` blank, voting is closed; with `closes_at` blank, it stays open.
- Planned (Voting App): Before opening, the site says voting is not open yet, with the opening time when one is set.
- Planned (Voting App): After closing, every voter page shows "Voting has closed, thank you" [D-0031].
- Planned (Voting App): Outside the window, the server rejects Start, votes, changes, and undo with 403.

### Privacy Note

- Planned (Voting App): A link at the bottom of every page opens a plain-language note [D-0007].
- Planned (Voting App): The note covers the random ID, the votes, the scrambled IP address, and when each is deleted.
- Planned (Voting App): It says names and contact details were removed, but a voter may still recognize a project or a talk.
- Planned (Voting App): It says the results are one data point and do not decide the program.
- Planned (Voting App): It links to the GitHub repo [D-0007].
- Planned (Voting App): There is no cookie banner, because the only voter cookie is the one voting needs [D-0003].

### Abuse Controls

- Planned (Voting App): Start sets a cookie holding a random 256-bit token, and the database stores only its SHA-256 hash [D-0003].
- Planned (Voting App): The cookie is `HttpOnly`, `Secure`, and `SameSite=Lax`, and is never set on page load, so link previews don't create voters.
- Planned (Voting App): The cookie expires 30 days after `closes_at`, or 180 days after it was last set when `closes_at` is blank [D-0031].
- Planned (Voting App): The database allows one vote per voter per card.
- Planned (Voting App): An IP address is stored only as an HMAC-SHA-256 hash under `IP_HASH_KEY`, with IPv6 addresses cut to their /64 first [D-0003].
- Planned (Voting App): The first 10 voters per IP hash count normally, set by `voters_per_ip`; later ones are flagged and can still vote [D-0026].
- Planned (Voting App): A voter whose median time between votes is under 1 second, over 20 or more cards, is flagged [D-0028].
- Planned (Voting App): Flagged voters see no difference, and the reason for the flag is stored.
- Planned (Voting App): A voter may send 60 votes a minute [D-0028].
- Planned (Voting App): An IP address may make 600 requests a minute and start 60 new voters an hour [D-0028].
- Planned (Voting App): Going over a limit returns 429 with `Retry-After`, and the app shows "Slow down a second" and retries [D-0027].
- Planned (Voting App): The client address comes from `X-Forwarded-For` only when the request arrives from the trusted proxy.
- Planned (Voting App): IP hashes are deleted 7 days after `closes_at`, set by `delete_ip_hashes_after_days`, and flags stay [D-0031].
- Planned (Voting App): The health check, which Docker calls every minute, performs that deletion when it is due.

### Organizer Dashboard

- Planned (Voting App): `/dashboard` uses HTTP Basic authentication with one shared password from `DASHBOARD_PASSWORD`, compared in constant time [D-0015].
- Planned (Voting App): An IP address gets 10 failed attempts a minute.
- Planned (Voting App): No page outside `/dashboard` shows results [D-0010].
- Planned (Voting App): The results table lists every active talk with its rank, code, title, "Can't miss it", "I'd go", "Not for me", and skip counts, and the share who would go.
- Planned (Voting App): Any column can be sorted.
- Planned (Voting App): Talks are ranked by the lower bound of the 95 percent Wilson score interval on the share who would go.
- Planned (Voting App): "Can't miss it" counts as "I'd go" in that share, and skips are left out.
- Planned (Voting App): Ties go to more "Can't miss it" votes, then more votes, then talk code, and talks with no votes come last.
- Planned (Voting App): Totals show voters, votes, votes per talk, flagged voters by reason, and the least-voted talks.
- Planned (Voting App): Community question results show the Yes, No, and Super yes counts for each.
- Planned (Voting App): Flagged voters are left out by default, with a switch to include them, and their number is always shown [D-0026].
- Planned (Voting App): An organizer can create, name, edit, and delete groups of similar talks, and see a group's results side by side [D-0023].
- Planned (Voting App): A talk belongs to at most one group, and grouping never changes votes or ranks.
- Planned (Voting App): Requests that change data are rejected unless they come from the site itself.
- Planned (Voting App): A CSV download holds the results table keyed by talk code and follows the flagged switch.

### PDF Report

- Planned (Voting App): The dashboard has a button that downloads the results as a PDF, behind the same password [D-0017].
- Planned (Voting App): The PDF is a fixed Jinja2 template with its own print stylesheet, rendered by WeasyPrint, so only the data changes between reports [D-0017].
- Planned (Voting App): Its sections are always, in order: summary, top 25, community questions, full ranking, and how to read this [D-0030].
- Planned (Voting App): The summary opens with the title, when the report was generated, the voting dates, and whether flagged voters are included.
- Planned (Voting App): The summary then shows voters, votes, votes per talk, and the number of flagged voters.
- Planned (Voting App): With no questions configured, that section says "No community questions were asked."
- Planned (Voting App): The last section explains the ranking and says the results are one data point.
- Planned (Voting App): Pages are numbered, and table headings repeat on each page.
- Planned (Voting App): The dashboard, CSV, and PDF share one results query, so their numbers always match.

### Configuration

- Planned (Voting App): `config.toml` holds `opens_at`, `closes_at`, `super_votes`, `stop_every`, `voters_per_ip`, the rate limits, `delete_ip_hashes_after_days`, and the `[[questions]]` list.
- Planned (Voting App): Each question has `id`, `text`, and an optional `detail` shown on its card.
- Planned (Voting App): `talks.json` is a list of objects with `code`, `title`, `description`, and an optional `withdrawn`.
- Planned (Voting App): Any other field in `talks.json` stops the app from starting, so speaker details cannot be loaded by accident.
- Planned (Voting App): The app also refuses to start on a duplicate ID, a time without a UTC offset, or a `closes_at` before `opens_at`, and names the problem.
- Planned (Voting App): `IP_HASH_KEY` and `DASHBOARD_PASSWORD` come from the environment, and the app refuses to start without them.
- Planned (Voting App): The repo includes `config.example.toml` and an invented `talks.example.json` for local development.

### Deployment

- Planned (Voting App): The repo has a `Dockerfile` and a `docker-compose.yml` whose service is named `voting`, because `dispatch` already uses `web` in the shared project [D-0013].
- Planned (Voting App): SQLite lives on a named volume, and migrations run before the app starts.
- Planned (Voting App): `talks.json` and `config.toml` are mounted read-only.
- Planned (Voting App): `just push-data` copies those two files to the droplet and nothing else.
- Planned (Voting App): `just backup` takes a consistent snapshot of the live database and copies it to the operator's machine [D-0033].
- Planned (Voting App): The image includes the fonts and Pango libraries WeasyPrint needs, so a PDF looks the same on a laptop and on the droplet.
- Planned (Infra Rollout): A pull request to the infrastructure repo adds this repo to the compose `include:` list and Ansible's `services_repos` [D-0034].
- Planned (Infra Rollout): It adds a Caddy site for `vote.pytx.org`, its DNS records in Terraform, and an encrypted env file [D-0016].
- Planned (Infra Rollout): It adds a `voting` target to that repo's `justfile`.
- Planned (Infra Rollout): Caddy passes the real visitor address to the app over both IPv4 and IPv6, checked from two networks before voting opens.

## Non-goals

- Voter accounts or logins [D-0037].
- Turnstile or any other human check [D-0028].
- Results on the public site [D-0037].
- Choosing talks automatically [D-0037].
- A "super no" vote [D-0037].
- Limits on talks per speaker [D-0012].
- Notice or an opt-out for speakers, because full descriptions go on the conference website anyway [D-0019].
- Flags for talks that do better among people who read the description [D-0021].
- Flags for talks whose votes come mostly from short ballots [D-0022].

## Component boundaries

Code is grouped by feature under `src/`, and route handlers stay thin over services that know nothing about FastAPI.

```mermaid
flowchart LR
    browser[Browser] --> caddy[Caddy] --> app[FastAPI app]
    app --> voting[voting]
    app --> dashboard[dashboard]
    app --> reports[reports]
    voting --> content[content]
    voting --> abuse[abuse]
    voting --> db[(SQLite)]
    dashboard --> results[results]
    reports --> results
    results --> content
    results --> db
```

| Component | Takes In | Gives Back | Responsible For |
|---|---|---|---|
| content | `talks.json`, `config.toml` | Validated talks, questions, and settings | Loading, checking, and the voting window |
| abuse | Client address, voter, vote times | Allow, block, or flag | Rate limits, IP hashing, flags, and hash deletion |
| voting | Voter token and a vote | The next card and the updated position | Voters, card order, votes, undo, limits, and review |
| results | Votes, talks, and the flagged switch | Ranked talks, question results, and totals | The one results query and the ranking |
| dashboard | Results and group edits | HTML pages and CSV | Authentication, tables, and groups |
| reports | Results | PDF bytes | The report template |

| Table | Holds |
|---|---|
| `voters` | Token hash, IP hash, flag reason, card order, position, created and last seen times |
| `votes` | Voter, card type, card ID, value, created and updated times; unique on voter, card type, and card ID |
| `talk_groups` | Group name |
| `talk_group_members` | Group and talk code; unique on talk code |

## Success criteria

- On a phone, a new voter goes from the link to their first vote in two taps or fewer, then votes by swiping.
- Closing the browser and coming back resumes at the same card with the same votes.
- With 100 simulated voters doing 25 talks each, 10 at a time, every talk gets at least 8 votes.
- Automated tests cover card order, question placement, the voting window, the "Can't miss it" limit, undo, withdrawal, late additions, every abuse limit, and ranking.
- Browser tests at phone size cover swipes, buttons, expanding a card, and resuming after a reload.
- A test loads talks that carry speaker fields and confirms the app refuses to start.
- Two reports from the same data and time have the same text, and every section appears with no votes, with no questions, and with the longest titles.
- `just check` passes, and the Docker image builds and serves the app.
