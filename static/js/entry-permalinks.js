(() => {
  const container = document.querySelector('[data-entry-table]');
  if (!container || !window.history.pushState) return;

  const activeClass = 'table-block-focused';
  const status = document.getElementById('entry-link-status');
  let statusTimer;
  let active = Array.from(container.querySelectorAll('.' + activeClass));
  const continuations = new Map();
  for (const row of container.querySelectorAll('[data-entry-continuation]')) {
    const key = row.dataset.entryContinuation;
    if (!continuations.has(key)) continuations.set(key, []);
    continuations.get(key).push(row);
  }

  function highlight(row) {
    for (const previous of active) previous.classList.remove(activeClass);
    active = row && row.id ? [row, ...(continuations.get(row.id) || [])] : [];
    for (const current of active) current.classList.add(activeClass);
  }

  function clearStatus() {
    clearTimeout(statusTimer);
    if (status) status.textContent = '';
  }

  function notifyAddressChanged(link) {
    if (!status) return;
    clearTimeout(statusTimer);
    const message = `The ${link.title.toLowerCase()} is now in the address bar.`;
    if (status.textContent !== message) status.textContent = message;
    statusTimer = setTimeout(clearStatus, 2000);
  }

  container.addEventListener('click', event => {
    if (event.defaultPrevented || event.button !== 0 || event.ctrlKey || event.metaKey ||
        event.shiftKey || event.altKey) return;
    const link = event.target.closest('.entry-link-cell > a.entry-permalink');
    if (!link || link.origin !== location.origin || link.pathname !== container.dataset.entryTable ||
        link.hasAttribute('download') || (link.target && link.target !== '_self')) return;
    const row = link.closest('.table-block');
    if (!row) return;
    if (link.href !== location.href) {
      try {
        const previous = active.length ? active[0].id : null;
        if (history.state?.numberdbEntry !== previous) {
          history.replaceState({...history.state, numberdbEntry: previous}, '');
        }
        history.pushState({numberdbEntry: row.id || null}, '', link.href);
      } catch {
        return;
      }
      notifyAddressChanged(link);
    }
    event.preventDefault();
    highlight(row);
  });

  window.addEventListener('popstate', event => {
    clearStatus();
    if (event.state?.numberdbEntry === undefined) return;
    const key = event.state.numberdbEntry;
    const row = key ? document.getElementById(key) : null;
    if (key && (!row || !container.contains(row))) {
      location.reload();
      return;
    }
    highlight(row);
    if (row && !location.hash) row.scrollIntoView({block: 'nearest', inline: 'nearest'});
  });
  window.addEventListener('pagehide', clearStatus);
})();
