// ABOUTME: The Alpine component for the voting deck. It shows what the server sends and sends the voter's choices.
// ABOUTME: The server decides what comes next and which answers a card offers; this file holds no voting rules.

const KEY_VALUES = { ArrowRight: 'yes', ArrowLeft: 'no', ArrowUp: 'super', s: 'skip' };
const MAIN_VALUES = ['no', 'super', 'yes'];
const BLOCKING = 'a, input, textarea, select, [contenteditable]';
const OPEN_DIALOG = 'dialog[open], [role="dialog"]:not([hidden])';

// A tap that lands just after a new card appears was aimed at the card before it, so it is ignored.
const SETTLE_MS = 350;

// The vote bar is fixed to the bottom of the window until it would take this share of the height. Then it
// moves into the page, below the card, so it never hides the card. The two limits keep it from flipping back.
const DOCK_ABOVE = 0.4;
const UNDOCK_BELOW = 0.35;
let settleTimer;

const LOAD_FAILED = 'The deck could not load. Check your connection and try again.';
const SAVE_FAILED = 'Your vote did not save. Check your connection and vote again.';
const SLOW_DOWN = 'Slow down a second, then vote again.';
const CLOSED = 'Voting is closed. Thank you for helping.';
const OUT_OF_PICKS = "You have used all of your Can't miss it votes. Pick I'd go instead.";

document.addEventListener('alpine:init', () => {
  Alpine.data('deck', () => ({
    card: null,
    seenCount: 0,
    superVotesLeft: 0,
    canUndo: false,
    stopPending: false,
    finished: false,
    loaded: false,
    busy: false,
    settled: false,
    expanded: false,
    inline: false,
    barHeight: 0,
    notice: '',
    announcement: '',

    init() {
      this.load();
      window.addEventListener('keydown', (event) => this.onKey(event));
      window.addEventListener('resize', () => this.fit());
      new ResizeObserver(() => this.fit()).observe(document.getElementById('actions'));
    },

    get seenLabel() {
      return this.loaded ? `${this.seenCount} ${this.seenCount === 1 ? 'talk' : 'talks'} seen` : '';
    },

    get accepting() {
      return this.settled && !this.busy;
    },

    get mainChoices() {
      const choices = this.card ? this.card.choices : [];
      return MAIN_VALUES.map((value) => choices.find((choice) => choice.value === value)).filter(Boolean);
    },

    get skipChoice() {
      return this.card ? this.card.choices.find((choice) => choice.value === 'skip') : undefined;
    },

    load() {
      return this.send('/api/deck', {}, LOAD_FAILED);
    },

    vote(value) {
      if (!this.accepting || !this.card || this.stopPending) return;
      if (!this.card.choices.some((choice) => choice.value === value)) return;
      const options = {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ value }),
      };
      return this.send(`/api/votes/${encodeURIComponent(this.card.id)}`, options, SAVE_FAILED);
    },

    undo() {
      if (!this.accepting || !this.canUndo || this.stopPending) return;
      return this.send('/api/undo', { method: 'POST' }, SAVE_FAILED);
    },

    keepGoing() {
      this.stopPending = false;
      this.settle();
      this.focusCard();
    },

    tapCard(event) {
      if (!this.card.description_html || event.target.closest('a, #card-description')) return;
      this.expanded = !this.expanded;
    },

    onKey(event) {
      if (event.ctrlKey || event.altKey || event.metaKey || event.shiftKey) return;
      const key = event.key.length === 1 ? event.key.toLowerCase() : event.key;
      const value = key === 'u' ? 'undo' : KEY_VALUES[key];
      if (!value || !this.card || this.stopPending) return;
      if (document.activeElement && document.activeElement.closest(BLOCKING)) return;
      if (document.querySelector(OPEN_DIALOG)) return;

      // With a description open, Up scrolls the page. Otherwise it votes, and the page stays put.
      if (event.key === 'ArrowUp') {
        if (this.expanded) return;
        event.preventDefault();
      }
      if (event.repeat) return;
      if (value === 'undo') this.undo();
      else this.vote(value);
    },

    // Sends one request, shows the state it returns, and keeps the current card when it fails.
    async send(url, options, failure) {
      if (this.busy) return;
      this.busy = true;
      this.notice = '';
      try {
        const response = await fetch(url, options);
        if (response.ok) {
          this.show(await response.json());
        } else {
          await this.explain(response, failure);
        }
      } catch (error) {
        this.notice = failure;
      } finally {
        this.busy = false;
      }
    },

    async explain(response, failure) {
      const body = await response.json().catch(() => ({}));
      if (response.status === 401) {
        window.location.assign('/');
      } else if (response.status === 409 && body.error === 'card_not_current') {
        this.show(body.state);
      } else if (response.status === 409 && body.error === 'super_votes_spent') {
        this.notice = OUT_OF_PICKS;
      } else if (response.status === 429) {
        this.notice = SLOW_DOWN;
      } else if (response.status === 403 && body.error === 'voting_closed') {
        this.notice = CLOSED;
      } else {
        this.notice = failure;
      }
    },

    show(state) {
      const arrived = !this.card || !state.card || state.card.id !== this.card.id;
      this.card = state.card;
      this.seenCount = state.seen_count;
      this.superVotesLeft = state.super_votes_left;
      this.canUndo = state.can_undo;
      this.stopPending = state.at_stop;
      this.finished = state.finished;
      this.loaded = true;
      if (!arrived) return;

      this.expanded = false;
      this.settle();
      if (state.card) {
        const kind = state.card.kind === 'question' ? 'Question from the organizers: ' : '';
        this.announcement = '';
        this.$nextTick(() => {
          this.announcement = kind + state.card.title;
        });
        this.focusCard();
      }
    },

    // Sizes the room the page leaves for the vote bar, and moves the bar into the page when it is too tall to float.
    fit() {
      const bar = document.getElementById('actions');
      if (bar.getClientRects().length === 0) return;
      this.barHeight = bar.offsetHeight;
      const limit = this.inline ? UNDOCK_BELOW : DOCK_ABOVE;
      this.inline = this.barHeight > limit * window.innerHeight;
    },

    // Holds back votes for a moment after a card appears.
    settle() {
      this.settled = false;
      clearTimeout(settleTimer);
      settleTimer = setTimeout(() => {
        this.settled = true;
      }, SETTLE_MS);
    },

    focusCard() {
      this.$nextTick(() => {
        window.scrollTo(0, 0);
        const card = document.getElementById('card');
        if (card) card.focus({ preventScroll: true });
      });
    },
  }));
});
