// ABOUTME: Makes the buttons on the review page change votes, through the same sender the deck uses.
// ABOUTME: A change shows its new choice and the new count of Can't miss it votes left once the server has saved it.

(() => {
  const notice = document.getElementById('notice');
  const picksLeft = document.getElementById('picks-left');
  let busy = false;

  function show(text, wait) {
    notice.textContent = text;
    notice.hidden = text === '';
    if (wait === null || wait === undefined) notice.removeAttribute('data-retry-in');
    else notice.dataset.retryIn = String(wait);
  }

  function markChoice(cardId, value) {
    for (const button of document.querySelectorAll(`button[data-card-id="${CSS.escape(cardId)}"]`)) {
      button.setAttribute('aria-pressed', button.dataset.value === value ? 'true' : 'false');
    }
  }

  async function change(button) {
    const title = button.closest('li').querySelector('h2').textContent;
    busy = true;
    show('', null);
    try {
      const result = await Votes.place({ id: button.dataset.cardId, title }, button.dataset.value, {
        notify: show,
        refocus: () => button.focus(),
      });
      show('', null);
      if (Votes.leaveIfNeeded(result)) return;
      if (result.changed) markChoice(result.changed, 'yes');
      if (result.kind === 'ok') markChoice(button.dataset.cardId, result.value);
      if (result.state) picksLeft.textContent = `Can't miss it votes left: ${result.state.super_votes_left}`;
      const text = Votes.noticeFor(result);
      if (text) show(text, null);
      else if (result.kind === 'not_current') show(Votes.MESSAGES.changedElsewhere, null);
    } finally {
      busy = false;
    }
  }

  // One change at a time, and a choice that is already shown sends nothing.
  document.addEventListener('click', (event) => {
    const button = event.target.closest('button[data-card-id]');
    if (!button || busy || button.getAttribute('aria-pressed') === 'true') return;
    change(button);
  });
})();
