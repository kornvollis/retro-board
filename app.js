'use strict';
const $ = (sel, root = document) => root.querySelector(sel);
const app = $('#app');
const dialog = $('#dialog');
const invite = $('#invite');
const connection = $('#connection');
const notice = $('#notice');
const codePattern = /^[A-HJ-NP-Z2-9]{8}$/;
const routeCode = location.pathname.match(/^\/r\/([A-HJ-NP-Z2-9]{8})$/)?.[1];
const stages = ['write', 'vote', 'discuss'];
const MAX_COLUMNS = 9;
const nextPhase = {write: ['vote', 'Open voting'], vote: ['discuss', 'Reveal results']};
const guides = {
  write: ['Quiet writing.', 'Add your thoughts. Teammates can see the counts, not your tickets, until voting opens.'],
  vote: ['Dot voting.', 'Pick the tickets worth discussing. Totals stay hidden until the facilitator reveals them.'],
  discuss: ['Discuss & decide.', 'Start with the top-voted tickets and give each next step an owner.'],
};
let board, timer, toastTimer, dragging, polling = false, writing = false, signing = false, connected = true;

function esc(value) {
  return String(value).replace(/[&<>"']/g, char => ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[char]));
}
function button(label, key, cls = '', attrs = '') {
  return `<button type="button" class="button ${cls}" data-key="${key}" ${attrs}>${label}</button>`;
}
function readRooms() {
  try { return JSON.parse(localStorage.getItem('retro-room.memberships') || '{}') || {}; }
  catch { return {}; }
}
const rooms = readRooms();
function saveRooms() {
  try { localStorage.setItem('retro-room.memberships', JSON.stringify(rooms)); } catch { /* same-page session still works */ }
}
function flash(message) {
  clearTimeout(toastTimer);
  notice.textContent = message;
  notice.hidden = false;
  toastTimer = setTimeout(() => { notice.hidden = true; }, 3500);
}
function setConnection(on) {
  connected = on;
  connection.classList.toggle('offline', !on);
  $('span', connection).textContent = on ? 'Live board' : 'Reconnecting';
  connection.title = on ? 'Live board' : 'Reconnecting';
}
async function api(path, payload, token) {
  const headers = {};
  if (payload) headers['Content-Type'] = 'application/json';
  if (token) headers.Authorization = 'Bearer ' + token;
  const result = await fetch(path, {method: payload ? 'POST' : 'GET', headers,
                                    body: payload ? JSON.stringify(payload) : undefined,
                                    signal: AbortSignal.timeout(8000)});
  const response = await result.json();
  if (!result.ok) throw Object.assign(new Error(response.error || 'Could not reach the board.'), {status: result.status});
  return response;
}
function readable(error) {
  return error.status ? error.message : 'Could not reach Retro Room. Check the connection and try again.';
}
function form(title, fields, submitLabel, handler, description = '', extra = '') {
  if (dialog.open) dialog.close();
  dialog.innerHTML = `<form><h2 id="dialog-title">${title}</h2>${description}${fields}
    <p class="form-error" role="alert" hidden></p><div class="dialog-foot">${extra}
      ${button('Cancel', 'dismiss')}<button class="button primary" type="submit">${submitLabel}</button></div></form>`;
  const el = $('form', dialog);
  const submit = $('button[type=submit]', el);
  const warning = $('.form-error', el);
  $('#dialog [data-key=dismiss]').onclick = () => dialog.close();
  el.onsubmit = async event => {
    event.preventDefault();
    if (submit.disabled) return;
    submit.disabled = true;
    warning.hidden = true;
    try {
      await handler(new FormData(el));
      if (dialog.contains(el)) dialog.close();
    } catch (error) {
      warning.textContent = readable(error);
      warning.hidden = false;
    } finally { submit.disabled = false; }
  };
  dialog.showModal();
}
function landing() {
  const recent = Object.keys(rooms).reverse().filter(code => codePattern.test(code)).slice(0, 4);
  app.innerHTML = `<section class="landing"><div class="landing-copy">
    <p class="eyebrow">The team retrospective</p><h1>Make the next<br>sprint <em>better.</em></h1>
    <p class="muted">Reflect on what worked, vote for what matters, and leave with a plan.</p>
    <div class="cluster">${button('Create a retro ↗', 'create', 'primary')}${button('Join with a code', 'join')}</div>
    ${recent.length ? `<div class="recent"><strong>Reopen:</strong> ${recent.map(code => `<a href="/r/${code}">${esc(rooms[code]?.title || code)}</a>`).join(' ')}</div>` : ''}
    <div class="landing-steps"><span><b>01</b> Write</span><span><b>02</b> Vote</span><span><b>03</b> Discuss</span></div>
    </div><aside class="preview" aria-label="Example board">
      <p class="eyebrow"><span>On the board</span><span>Example</span></p><h2>A better sprint starts here.</h2>
      <div class="sample-notes">
        <div class="sample keep"><span>01 / Worked</span><strong>Pairing made reviews easier.</strong><b>● ● ●</b></div>
        <div class="sample change"><span>02 / Friction</span><strong>Too many handoffs on release day.</strong><b>● ●</b></div>
        <div class="sample try"><span>03 / Try</span><strong>One release captain per sprint.</strong><b>● ● ● ●</b></div>
      </div>
    </aside></section>`;
}
function showJoin(message) {
  app.innerHTML = `<section class="landing"><div class="landing-copy"><p class="eyebrow">Room ${routeCode}</p>
    <h1>Join this retro.</h1><p class="muted">${esc(message || 'Pick a display name to see the board and take part.')}</p>
    <div class="cluster">${button('Join retro ↗', 'join', 'primary')}<a href="/" class="button">Home</a></div></div></section>`;
}
const nameField = '<label>Your display name<input name="name" required maxlength="40" placeholder="e.g. Alex" autocomplete="nickname"></label>';
function joinForm() {
  form('Join a retro', (routeCode ? '' : '<label>Room code<input name="code" required minlength="8" maxlength="8" placeholder="8 characters" autocomplete="off" autocapitalize="characters" spellcheck="false"></label>') + nameField,
    'Join retro', async data => {
      const code = routeCode || data.get('code').trim().toUpperCase();
      if (!codePattern.test(code)) throw Object.assign(new Error('Enter a valid eight-character room code.'), {status: 400});
      if (!routeCode && rooms[code]?.token) { location.assign(`/r/${code}`); return; }
      await signIn(`/api/rooms/${code}/join`, {name: data.get('name')});
    });
}
async function signIn(path, payload) {
  if (signing) return;
  signing = true;
  try {
    const {code, token} = await api(path, payload);
    rooms[code] = {token, title: payload.title};
    saveRooms();
    if (routeCode === code) await refresh();
    else location.assign(`/r/${code}`);
  } finally { signing = false; }
}
function onBoard(result) {
  if (board && result.revision <= board.revision) return;
  if (rooms[result.code]?.title !== result.title) {
    rooms[result.code].title = result.title;
    saveRooms();
  }
  board = result;
  renderBoard();
}
async function refresh() {
  if (polling || writing || dragging || !rooms[routeCode]?.token) return;
  polling = true;
  try {
    const result = await api(`/api/rooms/${routeCode}`, null, rooms[routeCode].token);
    if (!writing && !dragging) onBoard(result);
    setConnection(true);
  } catch (error) {
    if ([401, 404].includes(error.status)) {
      delete rooms[routeCode];
      saveRooms();
      board = null;
      invite.hidden = connection.hidden = true;
      showJoin(error.status === 404 ? 'That room was not found. Check the invite link.' : undefined);
    } else {
      setConnection(false);
      if (!board) app.innerHTML = `<p class="loading">${esc(readable(error))} Reconnecting…</p><a href="/">Back to home</a>`;
    }
  } finally { polling = false; }
}
async function mutate(op, fields) {
  if (writing) throw Object.assign(new Error('Another change is still saving. Try again.'), {status: 409});
  writing = true;
  try {
    const updated = await api(`/api/rooms/${routeCode}/change`, {op, ...fields}, rooms[routeCode].token);
    onBoard(updated);
    setConnection(true);
  } finally { writing = false; }
}
function canMove(note) {
  return note.mine || (board.you.host && board.phase !== 'write');
}
function noteHtml(note) {
  const {id, mine, author, voted, votes} = note;
  let control = '';
  if (board.phase === 'write' && mine) control = button('Edit', `edit:${id}`, 'small');
  if (board.phase === 'vote') control = button(voted ? '● Voted' : '○ Vote', `vote:${id}`, 'small vote',
    `aria-pressed="${voted}" aria-label="${voted ? 'Remove vote' : 'Vote'}: ${esc(note.text)}" ${!voted && !board.remaining ? 'disabled' : ''}`);
  if (board.phase === 'discuss') control = `<span class="score">● ${votes} ${votes === 1 ? 'vote' : 'votes'}</span>` +
    (board.you.host && !board.actions.some(action => action.id === id) ? button('+ Action', `action:${id}`, 'small') : '');
  const movable = canMove(note);
  if (movable) control += button('Move ↗', `move:${id}`, 'small move', `aria-label="Move ticket: ${esc(note.text)}"`);
  return `<article class="note" data-ticket="${id}"${movable ? ' draggable="true"' : ''}><p>${esc(note.text)}</p><div class="note-foot">
    <span class="by">${esc(author || 'Anonymous')}${mine ? ' · you' : ''}</span><div class="cluster">${control}</div></div></article>`;
}
function laneHtml({id: key, label, hint}) {
  const notes = board.tickets.filter(note => note.lane === key);
  const hidden = board.counts[key] - notes.length;
  const blank = board.phase === 'write' ? 'Nothing from you yet.' : 'No tickets in this lane.';
  return `<section class="lane ${key}" data-lane="${key}" aria-labelledby="lane-${key}"><div class="lane-head">
    <h2 id="lane-${key}">${esc(label)}</h2><div class="column-tools"><span class="count" aria-label="${board.counts[key]} tickets">${board.counts[key]}</span>
    ${board.you.host ? button('✎', `rename:${key}`, 'small rename', `aria-label="Rename column: ${esc(label)}" title="Rename column"`) : ''}</div>
    ${hint ? `<p>${esc(hint)}</p>` : ''}</div>
    <div class="pile">${notes.map(noteHtml).join('')}${hidden ? `<p class="empty">${hidden} ${hidden === 1 ? 'ticket' : 'tickets'} hidden until voting.</p>` : ''}
      ${!notes.length && !hidden ? `<p class="empty">${blank}</p>` : ''}
      ${board.phase === 'write' ? button('+ Add ticket', `note:${key}`, 'add', `aria-label="Add ticket: ${esc(label)}"`) : ''}
    </div></section>`;
}
function actionsHtml() {
  if (board.phase !== 'discuss') return '';
  return `<section class="actions" aria-labelledby="actions-title"><h2 id="actions-title">Action items</h2>
    ${board.actions.length ? `<ul>${board.actions.map(({id, done, text, owner}) => `<li class="${done ? 'done' : ''}">
      <span>${esc(text)}</span><span class="owner">${esc(owner)}</span>
      ${board.you.host ? button(done ? 'Reopen' : 'Mark done', `done:${id}`, 'small') : `<span class="score">${done ? 'Done' : 'Open'}</span>`}</li>`).join('')}</ul>` :
    `<p class="empty">${board.you.host ? 'Use “+ Action” on a ticket to give it an owner.' : 'No action items yet.'}</p>`}</section>`;
}
function renderBoard() {
  const key = app.contains(document.activeElement) ? document.activeElement.dataset.key : null;
  const {phase, title, people, you, remaining, budget, endsAt} = board;
  const [guideTitle, guideText] = guides[phase];
  const avatars = people.slice(0, 5).map(({name, host}) => `<span class="avatar" title="${esc(name)}${host ? ' · facilitator' : ''}">${esc(Array.from(name)[0].toUpperCase())}</span>`).join('');
  const stageLabels = ['Write', 'Vote', 'Discuss'];
  const next = nextPhase[phase];
  document.title = `${title} — Retro Room`;
  invite.hidden = connection.hidden = false;
  setConnection(connected);
  app.innerHTML = `<div class="room-head"><div><p class="eyebrow">Retrospective / ${routeCode}</p><h1>${esc(title)}</h1></div>
    <div class="room-meta"><div class="avatars" aria-label="Participants">${avatars}</div><small>${people.length} joined${you.host ? ' · You facilitate' : ` · ${esc(you.name)}`}</small></div></div>
    <div class="phase-bar"><ol class="stages" aria-label="Retro phases">${stages.map((stage, i) => `<li class="stage${stage === phase ? ' active' : ''}" ${stage === phase ? 'aria-current="step"' : ''}><span>0${i + 1}</span>${stageLabels[i]}</li>`).join('')}</ol>
      <div class="cluster">${endsAt ? '<span id="timer" class="timer" aria-label="Shared countdown"></span>' : ''}
      ${you.host && board.columns.length < MAX_COLUMNS ? button('+ Add column', 'add-column', 'small') : ''}
      ${you.host ? button(endsAt ? 'Timer settings' : 'Set timer', 'timer', 'small') : ''}
      ${you.host && next ? button(`${next[1]} →`, 'phase', 'small primary') : ''}
      ${phase === 'discuss' ? button('↓ Export recap', 'export', 'small') : ''}</div></div>
    <div class="guide"><p><strong>${guideTitle}</strong> ${guideText}</p>
      ${phase === 'vote' ? `<div class="dots" aria-label="${remaining} of ${budget} votes left">${Array.from({length:budget}, (_,i) => `<i aria-hidden="true" class="${i >= remaining ? 'spent' : ''}"></i>`).join('')} <span aria-hidden="true">${remaining} left</span></div>` : ''}</div>
    <div class="board">${board.columns.map(laneHtml).join('')}</div>${actionsHtml()}`;
  timer = $('#timer');
  tick();
  if (key) app.querySelector(`[data-key="${key}"]`)?.focus({preventScroll:true});
}
function tick() {
  if (!timer || !board?.endsAt) return;
  const left = Math.max(0, Math.ceil((board.endsAt - Date.now()) / 1000));
  const value = left ? `${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')}` : 'Time’s up';
  if (timer.textContent !== value) timer.textContent = value;
  timer.classList.toggle('finished', !left);
}
function showInvite() {
  const url = new URL(`/r/${routeCode}`, location.origin).href;
  const local = ['localhost', '127.0.0.1'].includes(location.hostname);
  form('Invite your team', `<label>Room link<input value="${esc(url)}" readonly></label><label>Room code<input value="${routeCode}" readonly></label>`,
    'Copy invite link', async () => {
      try {
        if (navigator.clipboard?.writeText) await navigator.clipboard.writeText(url);
        else throw new Error('Clipboard unavailable');
      } catch {
        const field = $('input', dialog);
        field.focus(); field.select();
        if (!document.execCommand('copy')) throw Object.assign(new Error('Copy the selected link manually.'), {status: 400});
      }
      flash('Invite link copied');
    }, `<p class="muted">${local ? 'This address only works on this Mac. For another device, run Retro Room on a trusted network and open it using the network address.' : 'Anyone who can reach this site and has the invite can join.'}</p>`);
}
function exportBoard() {
  const md = text => String(text).replace(/[^\S\r\n]+/g, ' ').replace(/[\r\n]+/g, ' ').replace(/[\\`*_{}\[\]()#+\-.!|<>~&]/g, '\\$&');
  const lines = [`# ${md(board.title)}`, '', '## Action items'];
  if (!board.actions.length) lines.push('No action items.');
  board.actions.forEach(a => lines.push(`- [${a.done ? 'x' : ' '}] ${md(a.text)} — ${md(a.owner)}`));
  board.columns.forEach(({id: key, label}) => {
    lines.push('', `## ${md(label)}`);
    board.tickets.filter(n => n.lane === key)
      .forEach(n => lines.push(`- **${n.votes} ${n.votes === 1 ? 'vote' : 'votes'}** — ${md(n.text)}`));
  });
  const url = URL.createObjectURL(new Blob([lines.join('\n') + '\n'], {type:'text/markdown;charset=utf-8'}));
  const link = document.createElement('a');
  link.href = url;
  link.download = `retro-${routeCode}.md`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  flash('Recap downloaded');
}
app.addEventListener('click', async event => {
  const target = event.target.closest('button[data-key]');
  if (!target) return;
  const [cmd, id] = target.dataset.key.split(':');
  const note = board?.tickets.find(n => n.id === id);
  if (cmd === 'create') {
    form('Create a retro', '<label>Retro title<input name="title" required maxlength="80" placeholder="e.g. Sprint 32 retro"></label>' + nameField,
      'Create retro', data => signIn('/api/rooms', Object.fromEntries(data)));
  } else if (cmd === 'join') joinForm();
  else if (cmd === 'rename' || cmd === 'add-column') {
    const column = board.columns.find(c => c.id === id);
    form(column ? 'Rename column' : 'Add a column',
      `<label>Column name<input name="label" required maxlength="48" value="${esc(column?.label || '')}" placeholder="e.g. Open questions"></label>`,
      column ? 'Save name' : 'Add column',
      data => mutate(column ? 'rename-column' : 'add-column', {lane:id, label:data.get('label')}));
  } else if (cmd === 'move' && note && canMove(note)) {
    form('Move ticket', `<label>Destination column<select name="lane">${board.columns.map(c =>
      `<option value="${c.id}"${c.id === note.lane ? ' selected' : ''}>${esc(c.label)}</option>`).join('')}</select></label>
      <label>Position<select name="anchor"></select></label>`, 'Move ticket',
      data => moveTicket(note.id, {lane: data.get('lane'), anchor: data.get('anchor') || null}),
      `<p class="muted">${esc(note.text)}</p>`);
    const column = $('select[name=lane]', dialog);
    const position = $('select[name=anchor]', dialog);
    function positions() {
      const tickets = board.tickets.filter(n => n.lane === column.value);
      const next = column.value === note.lane ? tickets[tickets.findIndex(n => n.id === id) + 1] : null;
      const label = text => text.replace(/\s+/g, ' ').slice(0, 64);
      position.replaceChildren(...tickets.filter(n => n.id !== id).map(n => new Option(`Before: ${label(n.text)}`, n.id)),
        new Option('End of column', ''));
      position.value = next?.id || '';
    }
    column.onchange = positions;
    positions();
  } else if (cmd === 'note') {
    form(`Add a ticket`, '<label>Ticket<textarea name="text" required maxlength="600" placeholder="One thought per ticket…"></textarea></label>' +
      '<label class="check"><input name="anonymous" type="checkbox"> Hide my name on this ticket</label>', 'Add ticket',
      data => mutate('ticket', {lane:id, text:data.get('text'), anonymous:data.has('anonymous')}), `<p class="muted">${esc(board.columns.find(c => c.id === id).label)} · Visible to others after writing ends.</p>`);
  } else if (cmd === 'edit' && note) {
    form('Edit ticket', `<label>Ticket<textarea name="text" required maxlength="600">${esc(note.text)}</textarea></label>`,
      'Save changes', data => mutate('edit', {id, text:data.get('text')}), '', button('Delete ticket', 'delete', 'danger'));
    $('[data-key=delete]', dialog).onclick = () => form('Delete this ticket?', '', 'Delete ticket', () => mutate('discard', {id}),
      '<p class="muted">This can’t be undone.</p>');
  } else if (cmd === 'phase') {
    const [phase, label] = nextPhase[board.phase];
    form(`${label}?`, '', label, () => mutate('phase', {phase}),
      `<p class="muted">${phase === 'vote' ? 'This reveals all tickets and closes writing.' : 'This closes voting and ranks tickets by their total votes.'} You can’t go back to the previous phase.</p>`);
  } else if (cmd === 'timer') {
    form('Shared countdown', '<label>Minutes<input type="number" name="minutes" required min="1" max="60" value="3"></label>', 'Start timer',
      data => mutate('timer', {seconds:Number(data.get('minutes')) * 60}), '<p class="muted">Everyone sees the same countdown. It won’t change the phase automatically.</p>',
      board.endsAt ? button('Clear timer', 'clear-timer') : '');
    const clear = $('[data-key=clear-timer]', dialog);
    if (clear) clear.onclick = async () => {
      try { await mutate('timer', {seconds:0}); dialog.close(); }
      catch (error) { flash(readable(error)); }
    };
  } else if (cmd === 'action' && note) {
    form('Make it an action', '<label>Owner<input name="owner" maxlength="40" required placeholder="Who will take this forward?"></label>',
      'Assign action', data => mutate('action', {id, owner:data.get('owner')}), `<p class="muted">${esc(note.text)}</p>`);
  } else if (cmd === 'vote' || cmd === 'done') {
    if (writing) return;
    target.disabled = true;
    try {
      if (cmd === 'vote' && note) await mutate('vote', {id, on:!note.voted});
      else if (cmd === 'done') {
        const action = board.actions.find(a => a.id === id);
        if (action) await mutate('done', {id, done:!action.done});
      }
    } catch (error) { flash(readable(error)); }
    finally { if (target.isConnected) target.disabled = false; }
  } else if (cmd === 'export') exportBoard();
});
async function moveTicket(id, destination) {
  const sameColumn = board.tickets.find(n => n.id === id)?.lane === destination.lane;
  await mutate('move', {id, ...destination});
  flash(sameColumn ? 'Ticket reordered' : `Moved to ${board.columns.find(c => c.id === destination.lane).label}`);
}

function dropPosition(event) {
  const lane = event.target.closest('[data-lane]');
  if (!lane || event.target.closest('.dragging')) return null;
  const cards = [...lane.querySelectorAll('.note:not(.dragging)')];
  if (!cards.length && lane.dataset.lane === dragging.lane) return null;
  const next = cards.find(card => {
    const rect = card.getBoundingClientRect();
    return event.clientY < rect.top + rect.height / 2;
  });
  return {lane, card: next || cards.at(-1), side: next ? 'before' : 'after'};
}
function showDropPosition(position) {
  const active = app.querySelector('.drop-target');
  if (active !== position?.lane) active?.classList.remove('drop-target');
  const edge = app.querySelector('[data-drop-edge]');
  if (edge !== position?.card) edge?.removeAttribute('data-drop-edge');
  position?.lane.classList.add('drop-target');
  if (position?.card) position.card.dataset.dropEdge = position.side;
}
function clearDrag() {
  dragging = null;
  app.querySelector('.dragging')?.classList.remove('dragging');
  showDropPosition(null);
}
app.addEventListener('dragstart', event => {
  const card = event.target.closest('.note[draggable=true]');
  if (!card || writing) { event.preventDefault(); return; }
  dragging = {id: card.dataset.ticket, lane: card.closest('[data-lane]').dataset.lane};
  event.dataTransfer.effectAllowed = 'move';
  event.dataTransfer.setData('text/plain', dragging.id);
  card.classList.add('dragging');
});
app.addEventListener('dragover', event => {
  if (!dragging) return;
  const position = dropPosition(event);
  showDropPosition(position);
  if (!position) return;
  event.preventDefault();
  event.dataTransfer.dropEffect = 'move';
});
app.addEventListener('dragleave', event => {
  const lane = event.target.closest('.drop-target');
  if (lane && !lane.contains(event.relatedTarget)) showDropPosition(null);
});
app.addEventListener('drop', async event => {
  if (!dragging) return;
  const position = dropPosition(event);
  if (!position) return;
  event.preventDefault();
  const {id} = dragging;
  clearDrag();
  try { await moveTicket(id, {lane: position.lane.dataset.lane, anchor: position.card?.dataset.ticket, side: position.side}); }
  catch (error) { flash(readable(error)); }
});
app.addEventListener('dragend', clearDrag);
invite.onclick = showInvite;
if (!routeCode) landing();
else {
  if (rooms[routeCode]?.token) refresh();
  else showJoin();
  setInterval(refresh, 1600);
  setInterval(tick, 250);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh(); });
}
