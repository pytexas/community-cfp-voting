# Decisions

- D-0001 (2026-12-16): What are we building?
  Answer: A community CFP voting and ranking system for PyTexas.
  It must be anonymous: no names, emails, companies, or other PII columns from pretalx.
- D-0002 (2026-12-16): Which submissions go to a vote, and do voters see committee scores?
  Answer: Talks only, no tutorials or leadership summit proposals.
  Drop withdrawn submissions and remove the committee scores.
- D-0003 (2026-12-16): How do people vote without accounts, and how is abuse limited?
  Answer: No login or account.
  A random ID in a cookie plus a soft limit per IP address, used only to prevent abuse, with no data collected back and no cookie banner needed.
- D-0004 (2026-12-16): What does voting look like?
  Answer: Tinder-style cards that work on mobile web, swiped left or right, with buttons as well.
  The card leads with the title only, and the voter can expand it to read the description.
  There is also a swipe for a super vote.
- D-0005 (2026-12-16): How are talks ordered and progress kept?
  Answer: The talks live in JSON, and a new user gets a generated random list for their order.
  Every vote updates their latest index, so they can come back and continue later.
- D-0006 (2026-12-16): Can voters change their votes?
  Answer: Yes, with an option to review and change votes, on the same device through the random ID.
- D-0007 (2026-12-16): Does the site explain what it stores?
  Answer: Yes, a disclaimer at the bottom of the page that opens an explanation, with a link to the GitHub repo.
- D-0008 (2026-12-16): When does voting open and close?
  Answer: Make it configurable, to be set when the dates are known.
- D-0009 (2026-12-16): Where will the link be shared?
  Answer: Discord and the mailing list.
  No public social posts, though others may share it, so the random ID and the IP soft limit both apply.
- D-0010 (2026-12-16): Who sees results?
  Answer: Organizers only, in a private dashboard.
- D-0011 (2026-12-16): How do community questions work?
  Answer: They are swipe cards too, answered yes, no, or super yes.
  They come from config with no limit on the number in code, and the real questions are added later.
- D-0012 (2026-12-16): Should talks per speaker be capped?
  Answer: No, because no speaker information is shown at all.
- D-0013 (2026-12-16): Where does it run?
  Answer: On the existing PyTexas infrastructure droplet, with its own docker compose file and a route to it.
- D-0014 (2026-12-16): What is it written in?
  Answer: Python with SQLite.
  Django or FastAPI was left open, and FastAPI was chosen because there are no accounts and only a few small tables.
- D-0015 (2026-12-16): How do organizers get into the dashboard?
  Answer: One shared password.
- D-0016 (2026-12-16): What address does the site use?
  Answer: vote.pytx.org.
- D-0017 (2026-12-16): Can results be exported?
  Answer: Yes, to a PDF built from templates so the report is always the same.
- D-0018 (2026-12-16): What happened with the original voting app?
  Answer: It was built by an organizer and has like 0 features. It's just one vote for the entire list. It's not what I wanted
- D-0019 (2026-12-16): Do speakers need notice that their descriptions will be shown, or a way to opt out?
  Answer: No. Full descriptions are what goes on the website anyway.
- D-0020 (2026-12-16): Should there be stopping points, since most voters won't finish 171 cards?
  Answer: Yes. Add the stopping point, and tell voters they can come back later.
- D-0021 (2026-12-16): Should the dashboard flag talks that do better among people who read the description?
  Answer: No. Speakers should write a good title, and this only takes a temperature.
- D-0022 (2026-12-16): Should the dashboard flag talks whose yes votes come mostly from very short ballots?
  Answer: No. The results are a data point, not the ultimate source of truth.
- D-0023 (2026-12-16): Should the dashboard let organizers group similar talks by hand, to read their results side by side?
  Answer: Yes.
- D-0024 (2026-12-16): What question does a swipe on a talk answer, and what are the labels?
  Answer: "Would you go to this talk?"
  Right is "I'd go", left is "Not for me", and up is "Can't miss it".
  Community questions keep Yes, No, and Super yes.
- D-0025 (2026-12-16): How many "Can't miss it" votes does each voter get, and what happens when they run out?
  Answer: 5 total, with swapping: an extra one offers to replace an earlier pick or vote "I'd go" instead.
  No reminders about unused ones. "If they don't use them that's on them."
- D-0026 (2026-12-16): What happens when many voters come from one IP address?
  Answer: The first 10 voters per address count normally, configurable.
  Later ones can still vote but are flagged, and flagged voters are left out of results by default, with a switch to include them.
- D-0027 (2026-12-16): Is there a hard limit on request rate?
  Answer: Yes, a requests-per-minute block is "100% needed. Automation will be an issue."
- D-0028 (2026-12-16): How is automated voting stopped?
  Answer: Four configurable layers now: 60 votes a minute per voter, 600 requests a minute per IP, 60 new voters an hour per IP, and flagging voters who typically take under 1 second per card over 20 or more cards.
  No Turnstile, ever: "I'm not doing a turnstile."
- D-0029 (2026-12-16): How does the talk list change while voting is open?
  Answer: By editing talks.json and restarting; no dashboard button.
  A withdrawn talk disappears from voting and rankings, its super votes are returned, and its votes stay stored.
  Edited text keeps its votes, and a late addition goes to the end of existing voters' orders.
- D-0030 (2026-12-16): Who is the PDF for, and what does it contain?
  Answer: Organizers only.
  In order: summary, top 25, and community questions up top, then the full ranking, then how to read this.
  No separate cover page and no similar-talks section; groups stay on the dashboard.
- D-0031 (2026-12-16): What happens to the data after voting closes?
  Answer: IP hashes are deleted automatically 7 days after closing, and flagged marks stay.
  Votes are kept, tied only to a random number.
  The cookie expires 30 days after closing, or 180 days after it was last set when no closing date is configured.
  The site shows a closed page, and the dashboard and PDF keep working.
- D-0032 (2026-12-16): What does the site look like?
  Answer: PyTexas 2027 branding, with the logo and colors copied into this repo.
  Community questions use a visibly different card.
- D-0033 (2026-12-16): How are votes backed up?
  Answer: A manual snapshot, `just backup`, that copies the live database to the operator's laptop.
- D-0034 (2026-12-16): Is the infrastructure repo pull request part of this build?
  Answer: Yes.
- D-0035 (2026-12-16): Which tools should the validator consult?
  Answer: The python:python and frontend-design skills, and no MCP servers.
- D-0036 (2026-12-16): Which rules always hold?
  Answer: Only talks.json reaches the server, no speaker details anywhere, no talk data or secrets in the public repo, no analytics or third-party scripts, and no raw IP addresses stored or logged.
  Python, FastAPI, SQLite, and SQLAlchemy, with no Node and no second database.
- D-0037 (2026-12-16): What is out of scope?
  Answer: Never: voter accounts, Turnstile, public results, automatic selection, and a "super no".
  Later if needed: continuous backups, other submission types, separate organizer logins, and other question types.
- D-0038 (2026-12-16): Should the Python rules be vendored into the repo?
  Answer: No. "We don't need to vendor the python rules, just use them here."
- D-0039 (2026-12-16): Are the small details right?
  Answer: Yes: a stopping point every 20 talks, Skip and Undo buttons, least-voted talks first with ties shuffled, questions placed by config, and arrow keys on a computer.
- D-0040 (2026-12-16): Can voters skip a community question?
  Answer: "No, we need those. Make it required."
