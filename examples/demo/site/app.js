// Tiny task app for the annai demo. No build step, no network.
// Board state lives in localStorage; "Reset demo" (or annai's setup hook) clears it.
const KEY = 'annai-demo-board';

const SEED = {
  todo: [
    { id: 1, title: 'Draft the quarterly newsletter', due: '2026-12-18', priority: 'high' },
    { id: 2, title: 'Book the community room', due: '2026-12-20', priority: 'medium' },
    { id: 3, title: 'Order new name badges', due: '2026-12-22', priority: 'low' },
    { id: 4, title: 'Update the volunteer roster', due: '2026-12-23', priority: 'medium' },
  ],
  done: [
    { id: 5, title: 'Send meeting minutes', due: '2026-12-10', priority: 'low' },
  ],
};

function load() {
  try {
    const s = JSON.parse(localStorage.getItem(KEY));
    if (s && Array.isArray(s.todo) && Array.isArray(s.done)) return s;
  } catch (e) {}
  return JSON.parse(JSON.stringify(SEED));
}
function save(state) { localStorage.setItem(KEY, JSON.stringify(state)); }

function fmtDate(iso) {
  if (!iso) return 'No date';
  const d = new Date(iso + 'T12:00:00');
  return d.toLocaleDateString('en-US', { month: 'short', day: 'numeric' });
}

function cardEl(task) {
  const el = document.createElement('div');
  el.className = 'card';
  el.dataset.id = task.id;
  el.innerHTML = `<div class="t"></div><div class="meta"><span class="d"></span><span class="tag"></span></div>`;
  el.querySelector('.t').textContent = task.title;
  el.querySelector('.d').textContent = fmtDate(task.due);
  const tag = el.querySelector('.tag');
  tag.textContent = task.priority;
  tag.classList.add(task.priority);
  return el;
}

function renderBoard(state, addedId) {
  for (const col of ['todo', 'done']) {
    const box = document.querySelector(`.col-${col} .cards`);
    box.replaceChildren(...state[col].map(cardEl));
    document.querySelector(`.col-${col} .count`).textContent = state[col].length;
  }
  if (addedId) document.querySelector(`.card[data-id="${addedId}"]`)?.classList.add('just-added');
}

// Drag with pointer events (works with real mice and Playwright's mouse).
function enableDrag(state) {
  let drag = null;
  document.querySelector('.board').addEventListener('pointerdown', (e) => {
    const card = e.target.closest('.card');
    if (!card || e.button !== 0) return;
    // No e.preventDefault() here: cancelling pointerdown suppresses the mouse
    // events that annai's cursor overlay follows. CSS user-select:none stops text selection.
    const r = card.getBoundingClientRect();
    const ghost = card.cloneNode(true);
    ghost.classList.add('dragging');
    ghost.style.width = r.width + 'px';
    ghost.style.left = r.left + 'px';
    ghost.style.top = r.top + 'px';
    document.body.appendChild(ghost);
    card.classList.add('placeholder');
    drag = { card, ghost, dx: e.clientX - r.left, dy: e.clientY - r.top };
  });
  const columnAt = (x, y) => document.elementFromPoint(x, y)?.closest('.column');
  document.addEventListener('pointermove', (e) => {
    if (!drag) return;
    drag.ghost.style.left = e.clientX - drag.dx + 'px';
    drag.ghost.style.top = e.clientY - drag.dy + 'px';
    const over = columnAt(e.clientX, e.clientY);
    document.querySelectorAll('.column').forEach((c) => c.classList.toggle('drop-target', c === over));
  });
  document.addEventListener('pointerup', (e) => {
    if (!drag) return;
    const over = columnAt(e.clientX, e.clientY);
    const id = Number(drag.card.dataset.id);
    drag.ghost.remove();
    drag.card.classList.remove('placeholder');
    document.querySelectorAll('.column').forEach((c) => c.classList.remove('drop-target'));
    drag = null;
    if (!over) return;
    const to = over.classList.contains('col-done') ? 'done' : 'todo';
    const from = to === 'done' ? 'todo' : 'done';
    const i = state[from].findIndex((t) => t.id === id);
    if (i < 0) return;
    const [task] = state[from].splice(i, 1);
    state[to].push(task);
    save(state);
    renderBoard(state);
  });
}

function initBoard() {
  const state = load();
  renderBoard(state);
  enableDrag(state);

  const backdrop = document.querySelector('.modal-backdrop');
  const form = document.querySelector('#task-form');
  const open = () => { form.reset(); backdrop.classList.add('open'); form.elements.title.focus(); };
  const close = () => backdrop.classList.remove('open');
  document.querySelector('#add-task').addEventListener('click', open);
  document.querySelector('#cancel').addEventListener('click', close);
  form.addEventListener('submit', (e) => {
    e.preventDefault();
    const title = form.elements.title.value.trim();
    if (!title) return;
    const id = Math.max(0, ...state.todo.map((t) => t.id), ...state.done.map((t) => t.id)) + 1;
    state.todo.push({ id, title, due: form.elements.due.value, priority: form.elements.priority.value });
    save(state);
    close();
    renderBoard(state, id);
  });
  document.querySelector('#reset').addEventListener('click', () => {
    localStorage.removeItem(KEY);
    location.reload();
  });
}

if (document.querySelector('.board')) initBoard();
