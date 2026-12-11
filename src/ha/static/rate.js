// Rate page: keyboard shortcuts and the instant next-joke swap. Progressive enhancement
// only: with JavaScript off, the same buttons submit the forms and the server redirects.
// The JSON carries the joke text and an opaque token, never anything about the author.
(function () {
  const form = document.getElementById('rate-form');
  if (!form) return;
  const tokenEl = document.getElementById('token');
  const reportToken = document.getElementById('report-token');
  const dlg = document.getElementById('report');
  const stage = document.getElementById('stage');
  let busy = false;

  function toast(t) {
    const el = document.getElementById('toast');
    el.textContent = t; el.classList.add('show');
    clearTimeout(toast.t); toast.t = setTimeout(() => el.classList.remove('show'), 900);
  }

  function drawProgress(p) {
    const pips = document.getElementById('pips');
    pips.innerHTML = '';
    for (let i = 1; i <= 20; i++) {
      const el = document.createElement('i');
      if (i < p.position) el.className = 'done';
      if (i === p.position) el.className = 'now';
      pips.appendChild(el);
    }
    document.getElementById('count').textContent = p.position;
    document.getElementById('togo').textContent = p.to_go + ' to go until your Big Reveal';
    document.getElementById('quip').textContent = p.quip;
  }

  async function send(url, body) {
    if (busy) return;
    busy = true;
    try {
      const res = await fetch(url, { method: 'POST', body, headers: { Accept: 'application/json' } });
      if (!res.ok) { location.reload(); return; }
      const d = await res.json();
      if (d.reveal_now) { location.href = '/reveal'; return; }
      if (!d.next) { location.reload(); return; }
      tokenEl.value = d.next.token;
      if (reportToken) reportToken.value = d.next.token;
      const jokeEl = document.getElementById('joke');
      jokeEl.textContent = d.next.text;
      jokeEl.classList.toggle('long', d.next.text.length > 160);  // same rule as rate.html
      stage.classList.remove('flash'); void stage.offsetWidth; stage.classList.add('flash');
      drawProgress(d.progress);
      toast(d.toast);
    } catch (e) {
      location.reload();
    } finally {
      busy = false;
    }
  }

  function act(action, btn) {
    const body = new FormData(form);
    body.set('action', action);
    if (btn && btn.dataset.score) {
      btn.classList.add('picked');
      setTimeout(() => { btn.classList.remove('picked'); send('/rate', body); }, 160);
    } else {
      send('/rate', body);
    }
  }

  document.querySelectorAll('button[form="rate-form"]').forEach(b => b.addEventListener('click', e => {
    e.preventDefault();
    act(b.value, b);
  }));

  document.querySelectorAll('[data-act="report"]').forEach(a => a.addEventListener('click', e => {
    e.preventDefault(); dlg.showModal();
  }));
  document.getElementById('r-cancel').addEventListener('click', e => { e.preventDefault(); dlg.close(); });
  document.getElementById('report-form').addEventListener('submit', e => {
    e.preventDefault();
    dlg.close();
    send('/report', new FormData(e.target));
  });

  document.addEventListener('keydown', e => {
    if (dlg && dlg.open) return;
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    if (e.key >= '1' && e.key <= '5') document.querySelector('[data-score="' + e.key + '"]').click();
    else if (e.key === 'g' || e.key === 'G') act('didnt');
    else if (e.key === 's' || e.key === 'S') act('skip');
  });
})();
