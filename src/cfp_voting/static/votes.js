// ABOUTME: Sends one vote at a time for the deck and the review page: retries, waits, and the Can't miss it swap dialog.
// ABOUTME: It decides nothing about voting. The server's answers say what happened, and this file only acts on them.

(() => {
  // Waits between tries after a network error or a server error. The last one repeats.
  const BACKOFF_MS = [1000, 2000, 4000, 8000, 15000, 30000];
  const DEFAULT_RETRY_AFTER_S = 2;
  const MAX_RETRY_AFTER_S = 60;

  const MESSAGES = {
    retrying: 'Your vote has not saved yet. Trying again.',
    slowDown: 'Slow down a second. Your vote will go through in a moment.',
    refused: 'That vote could not be saved. Reload the page and try again.',
    notSaved: 'the new vote was not saved. Reload the page to see your votes.',
    changedElsewhere: 'Your votes changed in another tab. Reload this page to see them.',
    checking: 'Checking your picks.',
    moving: 'Saving your change.',
    moved: "Your old pick is now I'd go, and your new Can't miss it is still saving.",
    pickChanged: 'One of your picks changed in another tab. Choose again.',
    taken: 'Another tab used the free vote, so the new vote was not saved.',
    takenAfterChange:
      'Your old pick is now "I\'d go", but another tab used the free vote. Reload the page to see your votes.',
  };

  // A page that is being left stops sending. A page that comes back from the browser's cache starts over.
  const stop = new AbortController();
  window.addEventListener('pagehide', () => stop.abort());
  window.addEventListener('pageshow', (event) => {
    if (event.persisted) window.location.reload();
  });

  // Waits for the time to pass, for the phone to come back online, or for the page to be left, whichever is first.
  function pause(milliseconds) {
    return new Promise((resolve) => {
      const finish = (reason) => {
        clearTimeout(timer);
        window.removeEventListener('online', online);
        stop.signal.removeEventListener('abort', leave);
        resolve(reason);
      };
      const online = () => finish('online');
      const leave = () => finish('stopped');
      const timer = setTimeout(() => finish('timer'), milliseconds);
      window.addEventListener('online', online);
      stop.signal.addEventListener('abort', leave);
    });
  }

  function retryAfter(response) {
    const seconds = Number.parseInt(response.headers.get('Retry-After'), 10);
    if (!Number.isFinite(seconds) || seconds < 0) return DEFAULT_RETRY_AFTER_S * 1000;
    return Math.min(seconds, MAX_RETRY_AFTER_S) * 1000;
  }

  // One request. It returns what happened, or throws when the network failed.
  async function attempt(cardId, value) {
    const response = await fetch(`/api/votes/${encodeURIComponent(cardId)}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ value }),
      signal: stop.signal,
    });
    if (response.ok) return { kind: 'ok', state: await response.json() };

    const body = await response.json().catch(() => ({}));
    if (response.status >= 500) return { kind: 'retry', message: MESSAGES.retrying };
    if (response.status === 429) return { kind: 'retry', message: MESSAGES.slowDown, wait: retryAfter(response) };
    if (response.status === 401) return { kind: 'signed_out' };
    if (response.status === 403 && body.error === 'voting_closed') return { kind: 'closed' };
    if (response.status === 409 && body.error === 'card_not_current') return { kind: 'not_current', state: body.state };
    if (response.status === 409 && body.error === 'super_votes_spent') return { kind: 'spent', picks: body.picks, state: body.state };
    return { kind: 'refused' };
  }

  // Sends a vote until the server answers for good. Sending the same vote twice is safe, so a lost answer is resent.
  // Results: ok, not_current, spent, closed, signed_out, refused, or stopped (the page was left).
  async function save(cardId, value, notify) {
    let step = 0;
    for (;;) {
      let outcome;
      try {
        outcome = await attempt(cardId, value);
      } catch (error) {
        if (stop.signal.aborted) return { kind: 'stopped' };
        outcome = { kind: 'retry', message: MESSAGES.retrying };
      }
      if (outcome.kind !== 'retry') return outcome;

      const wait = outcome.wait ?? BACKOFF_MS[Math.min(step++, BACKOFF_MS.length - 1)];
      notify(outcome.message, wait);
      const reason = await pause(wait);
      if (reason === 'stopped') return { kind: 'stopped' };
      if (reason === 'online') step = 0;
    }
  }

  // The dialog that offers to swap a Can't miss it. It is a real <dialog>, so the browser holds focus and handles Escape.
  const dialog = {
    locked: false,
    resolve: null,
    wired: false,

    get element() {
      return document.getElementById('swap-dialog');
    },

    wire() {
      if (this.wired) return;
      this.wired = true;
      const element = this.element;
      element.addEventListener('click', (event) => {
        const button = event.target.closest('button');
        if (!button || this.locked) return;
        if (button.dataset.pickId) this.answer({ pick: button.dataset.pickId });
        else if (button.id === 'swap-yes') this.answer({ yes: true });
        else if (button.id === 'swap-close') this.answer({ cancel: true });
      });

      // Escape closes the dialog, except while a change is being saved.
      element.addEventListener('cancel', (event) => {
        event.preventDefault();
        if (!this.locked) this.answer({ cancel: true });
      });

      // The dialog keeps Tab inside itself, going around from the last control to the first.
      element.addEventListener('keydown', (event) => {
        if (event.key !== 'Tab') return;
        const controls = [...element.querySelectorAll('button')].filter((control) => control.getClientRects().length > 0);
        const first = controls[0];
        const last = controls[controls.length - 1];
        const from = document.activeElement;
        if (event.shiftKey && (from === first || !controls.includes(from))) {
          event.preventDefault();
          last.focus();
        } else if (!event.shiftKey && from === last) {
          event.preventDefault();
          first.focus();
        }
      });
    },

    answer(choice) {
      const resolve = this.resolve;
      this.resolve = null;
      if (resolve) resolve(choice);
    },

    // Shows the picks and waits for the voter to choose one, to vote I'd go, or to close the dialog.
    choose(title, picks, note) {
      this.wire();
      const element = this.element;
      this.locked = false;
      element.querySelector('#swap-card').textContent = title;
      const noteElement = element.querySelector('#swap-note');
      noteElement.textContent = note;
      noteElement.hidden = note === '';
      this.report('', null);

      const list = element.querySelector('#swap-picks');
      list.replaceChildren(
        ...picks.map((pick) => {
          const item = document.createElement('li');
          const button = document.createElement('button');
          button.type = 'button';
          button.className = 'swap-pick';
          button.dataset.pickId = pick.id;
          button.textContent = pick.title;
          item.append(button);
          return item;
        }),
      );
      for (const button of element.querySelectorAll('button')) button.removeAttribute('aria-disabled');

      return new Promise((resolve) => {
        this.resolve = resolve;
        if (!element.open) element.showModal();
        element.querySelector('#swap-title').focus();
      });
    },

    // Tells the voter what is happening and keeps the buttons from sending anything else.
    working(text, wait) {
      this.locked = true;
      for (const button of this.element.querySelectorAll('button')) button.setAttribute('aria-disabled', 'true');
      this.report(text, wait);
    },

    report(text, wait) {
      const status = this.element.querySelector('#swap-status');
      status.textContent = text;
      if (wait === null || wait === undefined) status.removeAttribute('data-retry-in');
      else status.dataset.retryIn = String(wait);
    },

    close() {
      this.locked = false;
      this.resolve = null;
      if (this.element.open) this.element.close();
    },
  };

  // Offers the swap. Two requests make a swap: the old pick becomes I'd go, then the new vote is saved, retried
  // until the server answers. A swap changes at most one pick, and it ends there: if the new vote is then refused,
  // the dialog closes and the voter can start again from the current picks. The dialog only goes round again
  // when the chosen pick is no longer a Can't miss it, because nothing has been changed by then.
  // A result carries the pick that was turned into I'd go (changed), so the voter can be told and the page can
  // show it, and the newest state the server sent: the last thing the server said is what the page shows.
  async function swap(card, firstPicks, firstState) {
    let picks = firstPicks;
    let note = '';
    let changed;
    let latest = firstState;
    const send = async (cardId, value, report) => {
      const result = await save(cardId, value, report);
      latest = result.state ?? latest;
      return result;
    };
    const finish = (result) => ({ ...result, changed, state: latest });
    const report = (text, wait) => dialog.working(text, wait);

    for (;;) {
      const choice = await dialog.choose(card.title, picks, note);
      if (choice.cancel) return finish({ kind: 'cancelled' });

      if (choice.yes) {
        dialog.working(MESSAGES.moving, null);
        return finish({ ...(await send(card.id, 'yes', report)), value: 'yes' });
      }

      // Ask again first. The picks may have changed in another tab, and a pick that is no longer a Can't miss it
      // must not be turned into an I'd go. If a vote is free after all, this saves the new vote at once.
      dialog.working(MESSAGES.checking, null);
      const check = await send(card.id, 'super', report);
      if (check.kind !== 'spent') return finish({ ...check, value: 'super' });
      picks = check.picks;
      if (!picks.some((pick) => pick.id === choice.pick)) {
        note = MESSAGES.pickChanged;
        continue;
      }

      dialog.working(MESSAGES.moving, null);
      const moved = await send(choice.pick, 'yes', report);
      if (moved.kind !== 'ok') return finish(moved);
      changed = choice.pick;

      const placed = await send(card.id, 'super', (text, wait) => dialog.working(`${MESSAGES.moved} ${text}`, wait));

      // If another tab made the same pick a Can't miss it again, it has not changed.
      if (placed.kind === 'spent' && placed.picks.some((pick) => pick.id === changed)) changed = undefined;
      return finish({ ...placed, value: 'super' });
    }
  }

  function giveFocusBack(opener, fallback) {
    if (opener && opener !== document.body && opener.isConnected) opener.focus();
    else fallback();
  }

  // Saves a vote on a card. A Can't miss it over the limit opens the swap dialog.
  // ui.notify(text, wait) shows a retry message for the first request, and ui.refocus() puts focus on the page's
  // own default control. Later requests report inside the dialog.
  // Results are those of save, with the value that was recorded, or cancelled when the voter closed the dialog.
  async function place(card, value, ui) {
    const result = await save(card.id, value, ui.notify);
    if (result.kind !== 'spent') return { ...result, value };

    const opener = document.activeElement;
    let outcome;
    try {
      outcome = await swap(card, result.picks, result.state);
    } finally {
      dialog.close();
    }
    if (outcome.kind !== 'ok') giveFocusBack(opener, ui.refocus);
    return outcome;
  }

  // What to tell the voter about a result, or an empty string when there is nothing to say. When a pick was turned
  // into I'd go, this says so however the swap ended, because the voter was shown a dialog that promised a swap.
  function noticeFor(result) {
    if (result.kind === 'spent') return result.changed ? MESSAGES.takenAfterChange : MESSAGES.taken;
    if (result.changed === undefined) return result.kind === 'refused' ? MESSAGES.refused : '';
    return result.kind === 'ok' ? '' : `Your old pick is now "I'd go", but ${MESSAGES.notSaved}`;
  }

  // Leaves the page when the answer means this page is no longer the right one. It returns whether it did.
  function leaveIfNeeded(result) {
    if (result.kind === 'closed') window.location.reload();
    else if (result.kind === 'signed_out') window.location.assign('/');
    return result.kind === 'closed' || result.kind === 'signed_out';
  }

  window.Votes = { MESSAGES, place, leaveIfNeeded, noticeFor };
})();
