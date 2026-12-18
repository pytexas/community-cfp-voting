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

// The card stays on screen, with its description scrolling inside it, while the description can keep at least
// this many root font sizes of height. With less room than that, the card grows and the page scrolls.
const MIN_DESCRIPTION_REMS = 6;

// Swiping. A press that moves less than the slop is a tap. The threshold is a quarter of the card's width
// but never more than MAX_THRESHOLD, so a narrow card still takes a short swipe.
const SLOP = 10;
const MAX_THRESHOLD = 100;
const MAX_TILT_DEGREES = 15;
const FLY_MS = 240;
const SWIPE_VALUES = { right: 'yes', left: 'no', up: 'super' };

// Where the current touch or mouse press is. It lives outside the component because nothing on screen reads it.
const gesture = { pointers: new Set(), poisoned: false, start: null, suppressClick: false };

function reducedMotion() {
  return window.matchMedia('(prefers-reduced-motion: reduce)').matches;
}

const LOAD_FAILED = 'The deck could not load. Check your connection and try again.';
// An undo that gets no answer may still have happened, and a second one would remove another vote.
const UNDO_UNSURE = 'Your undo may not have gone through. The deck shows where you are now.';
const UNDO_UNSURE_OFFLINE = 'Your undo may not have gone through, and the deck could not reload. Reload the page to see where you are.';
const SLOW_DOWN_AGAIN = 'Slow down a second, then try again.';

document.addEventListener('alpine:init', () => {
  Alpine.data('deck', () => ({
    card: null,
    seenCount: 0,
    superVotesLeft: 0,
    canUndo: false,
    stopPending: false,
    done: false,
    finished: false,
    unsaved: false,
    retryIn: null,
    loaded: false,
    busy: false,
    settled: false,
    expanded: false,
    inline: false,
    contained: false,
    cardFits: true,
    descriptionScrolls: false,
    moreBelow: false,
    leaving: false,
    dragLabel: '',
    dragValue: '',
    barHeight: 0,
    notice: '',
    announcement: '',

    init() {
      this.load();
      window.addEventListener('keydown', (event) => this.onKey(event));
      window.addEventListener('resize', () => this.fit());
      new ResizeObserver(() => this.fit()).observe(document.getElementById('actions'));
      const measure = new ResizeObserver(() => this.measureCard());
      measure.observe(document.getElementById('card'));
      measure.observe(document.getElementById('card-description'));

      // Anything that is not a clean release puts the card back.
      window.addEventListener('pointermove', (event) => this.pointerMove(event));
      window.addEventListener('pointerup', (event) => this.pointerUp(event));
      window.addEventListener('pointercancel', (event) => this.pointerCancel(event));
      window.addEventListener('blur', () => this.cancelDrag());
      window.addEventListener('contextmenu', () => this.cancelDrag());
      document.documentElement.addEventListener('mouseleave', () => this.cancelDrag());
      document.addEventListener('visibilitychange', () => {
        if (document.visibilityState === 'hidden') this.cancelDrag();
      });
    },

    // Up votes only when the whole card is on screen. A card too tall for that scrolls the page instead.
    get canSwipeUp() {
      return this.cardFits;
    },

    // True while the description has more text than fits and focus is inside it, so the arrow keys scroll it.
    get readingDescription() {
      const focused = document.activeElement;
      return this.descriptionScrolls && Boolean(focused) && Boolean(focused.closest('#card-description'));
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
      if (!this.accepting || !this.card || this.paused) return null;
      if (!this.card.choices.some((choice) => choice.value === value)) return null;
      return this.place(value);
    },

    // A second undo would remove another vote, so Undo stays off until the server has sent a state. A 429 never
    // reached a route, so that undo did not happen and Undo comes back. When an undo gets no answer, or a 5xx,
    // the deck is read again, and that state says whether the undo happened.
    async undo() {
      if (!this.accepting || !this.canUndo || this.paused || this.unsaved) return;
      this.canUndo = false;
      const outcome = await this.send('/api/undo', { method: 'POST' }, UNDO_UNSURE_OFFLINE);
      if (outcome === 'refused') this.canUndo = true;
      if (outcome !== 'unknown') return;
      const reread = await this.send('/api/deck', {}, UNDO_UNSURE_OFFLINE);
      this.notice = reread === 'shown' ? UNDO_UNSURE : UNDO_UNSURE_OFFLINE;
    },

    keepGoing() {
      this.stopPending = false;
      this.settle();
      this.focusCard();
    },

    // "I'm done" keeps everything saved. Coming back later resumes at the next card, not at the goodbye.
    finishForNow() {
      this.stopPending = false;
      this.done = true;
      this.focusPanel('goodbye-title');
    },

    // Sends a vote and shows the answer. A failed send is retried by Votes until the server answers for good.
    async place(value) {
      this.busy = true;
      this.notice = '';
      try {
        const result = await Votes.place(this.card, value, {
          notify: (text, wait) => {
            this.notice = text;
            this.retryIn = wait;
            this.unsaved = true;
          },
          refocus: () => this.focusCard(),
        });
        this.notice = '';
        this.retryIn = null;
        this.unsaved = false;
        this.finish(result);
      } finally {
        this.busy = false;
        this.leaving = false;
      }
    },

    finish(result) {
      if (Votes.leaveIfNeeded(result)) return;
      if (result.state) this.show(result.state);
      this.notice = Votes.noticeFor(result);
    },

    tapCard(event) {
      // The click that ends a drag is not a tap. A click from the keyboard has no position and is always a tap.
      if (gesture.suppressClick && event.detail !== 0) {
        gesture.suppressClick = false;
        return;
      }
      if (!this.card.description_html || event.target.closest('a, #card-description')) return;
      this.expanded = !this.expanded;
      this.remeasure();
    },

    // Starts tracking a press. Nothing moves until it travels past the slop, so a tap and a link still work.
    pointerDown(event) {
      if (event.pointerType === 'mouse' && event.button !== 0) return;
      if (event.isPrimary) gesture.pointers.clear();
      gesture.pointers.add(event.pointerId);
      if (gesture.pointers.size > 1) {
        this.cancelDrag();
        gesture.poisoned = true;
        return;
      }
      gesture.poisoned = false;
      gesture.suppressClick = false;
      this.measureCard();

      // A mouse drag over the description selects text, so it does not swipe.
      const selecting = event.pointerType === 'mouse' && event.target.closest('#card-description');
      if (!event.isPrimary || !this.accepting || !this.card || this.paused || selecting) return;
      if (document.querySelector(OPEN_DIALOG)) return;
      const card = document.getElementById('card');

      // A vertical drag on a description with more text than fits scrolls that text, so it never votes.
      const onScrollingText = this.descriptionScrolls && Boolean(event.target.closest('#card-description'));
      gesture.start = {
        id: event.pointerId,
        x: event.clientX,
        y: event.clientY,
        rect: card.getBoundingClientRect(),
        threshold: Math.min(MAX_THRESHOLD, card.offsetWidth / 4),
        up: this.canSwipeUp && !onScrollingText,
        dragging: false,
      };
    },

    pointerMove(event) {
      const start = gesture.start;
      if (!start || event.pointerId !== start.id || gesture.poisoned) return;
      const outside =
        event.clientX < 0 || event.clientY < 0 || event.clientX > window.innerWidth || event.clientY > window.innerHeight;
      if (outside || (event.pointerType === 'mouse' && event.buttons !== 1)) {
        this.cancelDrag();
        return;
      }
      const dx = event.clientX - start.x;
      const dy = event.clientY - start.y;
      if (!start.dragging) {
        if (Math.hypot(dx, dy) < SLOP) return;
        start.dragging = true;
        document.getElementById('card').setPointerCapture(event.pointerId);
        window.getSelection().removeAllRanges();
      }
      this.track(dx, dy);
    },

    pointerUp(event) {
      gesture.pointers.delete(event.pointerId);
      if (gesture.pointers.size === 0) gesture.poisoned = false;
      const start = gesture.start;
      if (!start || event.pointerId !== start.id) return;
      gesture.start = null;
      if (!start.dragging) return;

      gesture.suppressClick = true;
      setTimeout(() => {
        gesture.suppressClick = false;
      }, 0);
      const value = this.dragValue;
      this.dragLabel = '';
      this.dragValue = '';
      if (!value || (event.pointerType === 'mouse' && event.button !== 0)) {
        this.putCardBack();
        return;
      }

      // The vote goes out at once. The card that was dragged flies off as a copy, so the next card never waits for it.
      const sent = this.vote(value);
      if (!sent) {
        this.putCardBack();
        return;
      }
      this.leaving = true;
      this.flyAway(value, start.rect);
      this.resetCard(false);
    },

    pointerCancel(event) {
      gesture.pointers.delete(event.pointerId);
      if (gesture.pointers.size === 0) gesture.poisoned = false;
      this.cancelDrag();
    },

    // Moves and tilts the card with the finger, and shows the label for what letting go would record.
    track(dx, dy) {
      const start = gesture.start;
      const horizontal = Math.abs(dx) >= Math.abs(dy);
      let value = '';
      if (horizontal && Math.abs(dx) >= start.threshold) value = dx > 0 ? SWIPE_VALUES.right : SWIPE_VALUES.left;
      if (!horizontal && dy < 0 && -dy >= start.threshold && start.up) value = SWIPE_VALUES.up;
      const choice = this.card.choices.find((candidate) => candidate.value === value);
      this.dragValue = choice ? value : '';
      this.dragLabel = choice ? choice.label : '';

      if (reducedMotion()) return;
      const lift = start.up ? Math.min(dy, 0) : 0;
      const tilt = Math.max(-MAX_TILT_DEGREES, Math.min(MAX_TILT_DEGREES, dx / 12));
      const card = document.getElementById('card');
      card.style.transition = 'none';
      card.style.transform = `translate(${dx}px, ${lift}px) rotate(${tilt}deg)`;
    },

    cancelDrag() {
      const start = gesture.start;
      gesture.start = null;
      if (!start || !start.dragging) return;
      gesture.suppressClick = true;
      setTimeout(() => {
        gesture.suppressClick = false;
      }, 0);
      this.dragLabel = '';
      this.dragValue = '';
      this.putCardBack();
    },

    putCardBack() {
      this.resetCard(true);
    },

    resetCard(animated) {
      const card = document.getElementById('card');
      card.style.transition = animated && !reducedMotion() ? 'transform 150ms ease-out' : 'none';
      card.style.transform = '';
    },

    // Draws a copy of the card leaving in the direction of the vote. It is only for the eye.
    flyAway(value, rect) {
      if (reducedMotion()) {
        this.leaving = false;
        return;
      }
      const card = document.getElementById('card');
      const ghost = document.createElement('div');
      ghost.className = 'deck-card deck-ghost';
      ghost.dataset.kind = this.card.kind;
      ghost.setAttribute('aria-hidden', 'true');
      Object.assign(ghost.style, {
        left: `${rect.left}px`,
        top: `${rect.top}px`,
        width: `${rect.width}px`,
        height: `${Math.min(rect.height, window.innerHeight)}px`,
      });
      const prompt = document.createElement('p');
      prompt.className = 'deck-prompt';
      prompt.textContent = document.querySelector('.deck-prompt').textContent;
      const title = document.createElement('p');
      title.className = 'deck-title';
      title.textContent = this.card.title;
      ghost.append(prompt, title);
      document.body.append(ghost);

      const distance = { yes: [window.innerWidth, 0, 25], no: [-window.innerWidth, 0, -25], super: [0, -window.innerHeight, 0] };
      const [x, y, turn] = distance[value];
      const from = card.style.transform || 'none';
      const flight = ghost.animate(
        [
          { transform: from, opacity: 1 },
          { transform: `translate(${x}px, ${y}px) rotate(${turn}deg)`, opacity: 0 },
        ],
        { duration: FLY_MS, easing: 'ease-in', fill: 'forwards' },
      );
      flight.onfinish = () => {
        ghost.remove();
        this.leaving = false;
      };
    },

    get paused() {
      return this.stopPending || this.done;
    },

    onKey(event) {
      if (event.ctrlKey || event.altKey || event.metaKey || event.shiftKey) return;
      const key = event.key.length === 1 ? event.key.toLowerCase() : event.key;
      const value = key === 'u' ? 'undo' : KEY_VALUES[key];
      if (!value || this.paused || (!this.card && !this.finished)) return;
      if (document.activeElement && document.activeElement.closest(BLOCKING)) return;
      if (document.querySelector(OPEN_DIALOG)) return;
      if (event.key.startsWith('Arrow') && this.readingDescription) return;

      // On a card too tall for the screen, Up scrolls the page. Otherwise it votes, and the page stays put.
      if (event.key === 'ArrowUp') {
        this.measureCard();
        if (!this.cardFits) return;
        event.preventDefault();
      }
      if (event.repeat) return;
      if (value === 'undo') this.undo();
      else if (this.card) this.vote(value);
    },

    // Sends one request, shows the state it returns, and keeps the current card when it fails.
    // Returns 'shown' when the server's state was shown, 'refused' for a 429 (nothing was done), else 'unknown'.
    async send(url, options, failure) {
      if (this.busy) return 'unknown';
      this.busy = true;
      this.notice = '';
      try {
        const response = await fetch(url, options);
        if (response.ok) {
          this.show(await response.json());
          return 'shown';
        }
        return await this.explain(response, failure);
      } catch (error) {
        this.notice = failure;
        return 'unknown';
      } finally {
        this.busy = false;
        this.leaving = false;
      }
    },

    async explain(response, failure) {
      const body = await response.json().catch(() => ({}));
      if (response.status === 401) {
        window.location.assign('/');
      } else if (response.status === 409 && body.error === 'card_not_current') {
        this.show(body.state);
        return 'shown';
      } else if (response.status === 429) {
        this.notice = SLOW_DOWN_AGAIN;
        return 'refused';
      } else if (response.status === 403 && body.error === 'voting_closed') {
        window.location.reload();
      } else {
        this.notice = failure;
      }
      return 'unknown';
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

      // A new card starts with its description showing. The voter can hide it.
      this.expanded = Boolean(state.card && state.card.description_html);
      this.done = false;
      this.settle();
      this.$nextTick(() => {
        document.getElementById('card-description').scrollTop = 0;
        this.measureCard();
      });
      if (state.at_stop) {
        this.announcement = '';
        this.$nextTick(() => {
          this.announcement = `Thank you. ${this.seenLabel}. Your votes are saved.`;
        });
        this.focusPanel('stop-title');
      } else if (state.card) {
        const kind = state.card.kind === 'question' ? 'Question from the organizers: ' : '';
        this.announcement = '';
        this.$nextTick(() => {
          this.announcement = kind + state.card.title;
        });
        this.focusCard();
      } else if (state.finished) {
        this.focusPanel('finished-title');
      }
    },

    // Sizes the room the page leaves for the vote bar, and moves the bar into the page when it is too tall to float.
    fit() {
      const bar = document.getElementById('actions');
      if (bar.getClientRects().length === 0) return;
      this.barHeight = bar.offsetHeight;
      const limit = this.inline ? UNDOCK_BELOW : DOCK_ABOVE;
      this.inline = this.barHeight > limit * window.innerHeight;
      this.measureCard();
    },

    // Measures the card once the page shows a change to it, so the next touch reads the card as it is now.
    remeasure() {
      this.$nextTick(() => this.measureCard());
    },

    // Reads the card as it is drawn now: whether it can stay on screen with its description scrolling inside it,
    // whether all of it is on screen, and whether the description has more text than fits.
    // A card that reaches below the visible area has to be scrolled, so it must not trap vertical touches.
    measureCard() {
      const card = document.getElementById('card');
      const bar = document.getElementById('actions');
      if (gesture.start || card.getClientRects().length === 0) return;
      const contained = this.roomForCard(card);
      if (contained !== this.contained) {
        this.contained = contained;
        this.remeasure();
      }
      const floor = !this.inline && bar.getClientRects().length > 0 ? bar.getBoundingClientRect().top : window.innerHeight;
      this.cardFits = card.getBoundingClientRect().bottom + window.scrollY <= floor + 1;
      this.measureDescription();
    },

    // Says whether the card can stay between the header and the vote bar. Every number read here is the same
    // whichever way the card is laid out, so the answer cannot flip back and forth.
    roomForCard(card) {
      if (this.inline) return false;
      const description = document.getElementById('card-description');
      const footer = document.querySelector('.deck-footer');
      const rem = parseFloat(getComputedStyle(document.documentElement).fontSize);
      const edges = card.offsetHeight - card.clientHeight + parseFloat(getComputedStyle(card).paddingBottom);

      // What the card needs: everything above the description, and a few lines of the description when it shows.
      const shown = description.getClientRects().length > 0;
      const parts = [...card.children].filter((part) => part !== description && part.getClientRects().length > 0);
      const partsEnd = Math.max(0, ...parts.map((part) => part.offsetTop + part.offsetHeight));
      const needed = shown ? description.offsetTop + MIN_DESCRIPTION_REMS * rem + edges : partsEnd + edges;

      // What the window leaves: from the card's top edge down to the footer link above the vote bar.
      let top = 0;
      for (let box = card; box; box = box.offsetParent) top += box.offsetTop;
      const below = footer.offsetHeight + parseFloat(getComputedStyle(footer).marginTop) + rem;
      return needed <= window.innerHeight - this.barHeight - below - top;
    },

    measureDescription() {
      const description = document.getElementById('card-description');
      const hidden = description.scrollHeight - description.clientHeight;
      this.descriptionScrolls = this.contained && hidden > 1;
      this.moreBelow = this.descriptionScrolls && description.scrollTop < hidden - 1;
    },

    // Holds back votes for a moment after a card appears.
    settle() {
      this.settled = false;
      clearTimeout(settleTimer);
      settleTimer = setTimeout(() => {
        this.settled = true;
      }, SETTLE_MS);
    },

    // Moves focus to a panel's heading once the panel is on screen, so a screen reader starts reading there.
    focusPanel(id) {
      this.$nextTick(() => {
        window.scrollTo(0, 0);
        const heading = document.getElementById(id);
        heading.focus({ preventScroll: true });
        if (document.activeElement !== heading) requestAnimationFrame(() => heading.focus({ preventScroll: true }));
      });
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
