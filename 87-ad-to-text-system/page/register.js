if (!root) return;
function eventId() {
  if (typeof crypto.randomUUID === 'function') return crypto.randomUUID();
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 15) | 64;
  bytes[8] = (bytes[8] & 63) | 128;
  const hex = Array.from(bytes, b => b.toString(16).padStart(2, '0')).join('');
  return [hex.slice(0,8),hex.slice(8,12),hex.slice(12,16),hex.slice(16,20),hex.slice(20)].join('-');
}
function atsSelect(text) {
  try {
    const selection = window.getSelection ? window.getSelection() : null;
    if (!selection) return false;
    const range = document.createRange();
    range.selectNodeContents(text);
    try {
      if (!text.hasAttribute('tabindex')) text.setAttribute('tabindex', '-1');
      text.focus({ preventScroll: true });
    } catch { /* Focus is a convenience only. */ }
    selection.removeAllRanges();
    selection.addRange(range);
    return selection.toString() === text.textContent;
  } catch { return false; }
}

const viewed = new Set();
function prepare() {
  const text = root.querySelector('pre');
  const link = root.querySelector('.ats-link');
  const copy = root.querySelector('button');
  const draft = wireTextLink(link, text, config);
  root.querySelectorAll('[data-qr]').forEach(qr => {
    qr.hidden = qr.dataset.qr !== draft.code[5];
  });
  copy.hidden = false;
  const note = root.querySelector('[role="status"]');
  note.setAttribute('aria-live', 'polite');
  note.textContent = '';
  copy.onclick = async () => {
    try {
      await navigator.clipboard.writeText(draft.body);
      if (text.textContent === draft.body) note.textContent = ' Copied. Paste into Messages to review and send.';
    } catch {
      if (text.textContent !== draft.body) return;
      note.textContent = atsSelect(text)
        ? ' Text selected. Choose Copy, then paste into Messages.'
        : ' Press and hold the message, choose Select All, then Copy.';
    }
  };
  function record(kind) {
    try {
      const body = JSON.stringify({visitScope:config.visitScope, code:draft.code, kind, eventId:eventId()});
      fetch(config.endpoint, {
        method:'POST', credentials:'omit', mode:'cors', redirect:'error',
        referrerPolicy:'no-referrer', keepalive:true, body
      }).catch(() => {});
    } catch { /* Analytics is optional. The native link stays usable. */ }
  }
  link.onclick = () => { record('tap'); };
  if (!viewed.has(draft.code)) {
    viewed.add(draft.code);
    record('view');
  }
}
prepare();
window.addEventListener('pageshow', e => { if (e.persisted && root.isConnected) prepare(); });
