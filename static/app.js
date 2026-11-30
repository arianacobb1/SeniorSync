const $ = (selector) => document.querySelector(selector);
const assignmentList = $('#assignments');
const assignmentForm = $('#assignment-form');
const statusText = {
  'overdue': 'Overdue',
  'due-soon': 'Due soon',
  'upcoming': 'Upcoming',
  'completed': 'Done',
};

let assignments = [];   // latest list from the server
let editingId = null;   // id of the assignment being edited, or null when adding
let authMode = 'login'; // 'login' or 'signup'

// Every request goes through here: sends JSON and sends you back to the
// login screen if your session has expired.
async function api(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: {'Content-Type': 'application/json', ...(options.headers || {})},
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
  });
  const data = await response.json().catch(() => ({}));
  if (response.status === 401 && !path.startsWith('/api/login')) showAuth();
  return {ok: response.ok, status: response.status, data};
}

// Turn the server's days_left number into friendly text, e.g. "Due tomorrow".
function deadlineText(daysLeft) {
  if (daysLeft === 0) return 'Due today';
  if (daysLeft === 1) return 'Due tomorrow';
  if (daysLeft > 1) return `Due in ${daysLeft} days`;
  if (daysLeft === -1) return '1 day overdue';
  return `${-daysLeft} days overdue`;
}

function prettyDate(isoDate) {
  const [year, month, day] = isoDate.split('-').map(Number);
  return new Date(year, month - 1, day).toLocaleDateString(undefined, {
    weekday: 'short', month: 'short', day: 'numeric',
  });
}

// ---------- logging in and out ----------

function showAuth() {
  $('#auth-view').hidden = false;
  $('#app-view').hidden = true;
  $('#account').hidden = true;
}

function showApp(email) {
  $('#auth-view').hidden = true;
  $('#app-view').hidden = false;
  $('#account').hidden = false;
  $('#account-email').textContent = email;
  refresh();
}

function setAuthMode(mode) {
  authMode = mode;
  const signingUp = mode === 'signup';
  $('#tab-login').classList.toggle('active', !signingUp);
  $('#tab-signup').classList.toggle('active', signingUp);
  $('#tab-login').setAttribute('aria-selected', String(!signingUp));
  $('#tab-signup').setAttribute('aria-selected', String(signingUp));
  $('#auth-submit').firstChild.textContent = signingUp ? 'Create account ' : 'Log in ';
  $('#password').autocomplete = signingUp ? 'new-password' : 'current-password';
  $('#password-hint').hidden = !signingUp;
  $('#auth-message').textContent = '';
}

$('#tab-login').addEventListener('click', () => setAuthMode('login'));
$('#tab-signup').addEventListener('click', () => setAuthMode('signup'));

$('#auth-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  const form = event.currentTarget; // save it now: currentTarget is gone after the await
  const values = Object.fromEntries(new FormData(form).entries());
  const result = await api(authMode === 'signup' ? '/api/signup' : '/api/login', {
    method: 'POST', body: values,
  });
  if (!result.ok) {
    $('#auth-message').textContent = result.data.error || 'Something went wrong. Try again.';
    return;
  }
  form.reset();
  showApp(result.data.email);
});

$('#logout').addEventListener('click', async () => {
  await api('/api/logout', {method: 'POST', body: {}});
  stopEditing();
  showAuth();
});

// ---------- the assignment list ----------

async function refresh() {
  const [list, summary] = await Promise.all([api('/api/assignments'), api('/api/summary')]);
  if (!list.ok || !summary.ok) return;
  assignments = list.data;
  $('#total').textContent = summary.data.total;
  $('#soon').textContent = summary.data.due_soon;
  $('#overdue').textContent = summary.data.overdue;
  $('#done').textContent = summary.data.completed;
  updateCourseChoices();
  render();
}

function updateCourseChoices() {
  const courses = [...new Set(assignments.map((item) => item.course))].sort();
  const filter = $('#course-filter');
  const picked = filter.value;
  filter.replaceChildren(new Option('All courses', ''), ...courses.map((c) => new Option(c, c)));
  filter.value = courses.includes(picked) ? picked : '';
  $('#course-options').replaceChildren(...courses.map((c) => new Option(c)));
}

function render() {
  const course = $('#course-filter').value;
  const showCompleted = $('#show-completed').checked;
  const visible = assignments.filter((item) =>
    (!course || item.course === course) && (showCompleted || !item.completed_at));

  $('#assignment-count').textContent = visible.length === assignments.length
    ? `${assignments.length} tracked`
    : `${visible.length} of ${assignments.length} shown`;
  assignmentList.replaceChildren();

  if (!visible.length) {
    const message = document.createElement('p');
    message.className = 'empty';
    message.textContent = assignments.length
      ? 'Nothing matches these filters.'
      : 'Your list is empty. Add your first assignment!';
    assignmentList.append(message);
    return;
  }
  for (const item of visible) assignmentList.append(assignmentRow(item));
}

function assignmentRow(item) {
  const row = document.createElement('article');
  row.className = `assignment ${item.completed_at ? 'done' : ''} ${item.id === editingId ? 'editing' : ''}`;

  const box = document.createElement('input');
  box.type = 'checkbox';
  box.checked = !!item.completed_at;
  box.setAttribute('aria-label', `Mark ${item.title} complete`);
  box.addEventListener('change', async () => {
    const result = await api(`/api/assignments/${item.id}`, {
      method: 'PATCH', body: {completed: box.checked},
    });
    if (!result.ok) alert(result.data.error || 'Could not update assignment.');
    await refresh();
  });

  const info = document.createElement('div');
  info.className = 'assignment-info';
  const title = document.createElement('strong');
  title.textContent = item.title;
  const meta = document.createElement('small');
  // Completed work isn't "overdue" anymore, so only show the date for it.
  const when = item.completed_at
    ? `Due ${prettyDate(item.due_date)}`
    : `${deadlineText(item.days_left)} · ${prettyDate(item.due_date)}`;
  meta.textContent = `${item.course} · ${when}`;
  info.append(title, meta);
  if (item.notes) {
    const notes = document.createElement('p');
    notes.className = 'notes';
    notes.textContent = item.notes;
    info.append(notes);
  }

  const status = document.createElement('span');
  status.className = `status ${item.urgency}`;
  status.textContent = statusText[item.urgency];

  const actions = document.createElement('div');
  actions.className = 'row-actions';
  const edit = document.createElement('button');
  edit.type = 'button';
  edit.className = 'icon';
  edit.textContent = 'Edit';
  edit.setAttribute('aria-label', `Edit ${item.title}`);
  edit.addEventListener('click', () => startEditing(item));
  const remove = document.createElement('button');
  remove.type = 'button';
  remove.className = 'icon danger';
  remove.textContent = 'Delete';
  remove.setAttribute('aria-label', `Delete ${item.title}`);
  remove.addEventListener('click', async () => {
    if (!confirm(`Delete "${item.title}"? This can't be undone.`)) return;
    const result = await api(`/api/assignments/${item.id}`, {method: 'DELETE', body: {}});
    if (!result.ok) alert(result.data.error || 'Could not delete assignment.');
    if (editingId === item.id) stopEditing();
    await refresh();
  });
  actions.append(edit, remove);

  row.append(box, info, status, actions);
  return row;
}

$('#course-filter').addEventListener('change', render);
$('#show-completed').addEventListener('change', render);

// ---------- adding and editing ----------

function startEditing(item) {
  editingId = item.id;
  assignmentForm.title.value = item.title;
  assignmentForm.course.value = item.course;
  assignmentForm.due_date.value = item.due_date;
  assignmentForm.notes.value = item.notes || '';
  $('#form-title').textContent = 'Edit assignment';
  $('#form-submit').firstChild.textContent = 'Save changes ';
  $('#cancel-edit').hidden = false;
  $('#form-message').textContent = '';
  render();
  assignmentForm.title.focus();
}

function stopEditing() {
  editingId = null;
  assignmentForm.reset();
  $('#form-title').textContent = 'Add an assignment';
  $('#form-submit').firstChild.textContent = 'Add assignment ';
  $('#cancel-edit').hidden = true;
  $('#form-message').textContent = '';
  render();
}

$('#cancel-edit').addEventListener('click', stopEditing);

assignmentForm.addEventListener('submit', async (event) => {
  event.preventDefault();
  const values = Object.fromEntries(new FormData(assignmentForm).entries());
  const result = editingId
    ? await api(`/api/assignments/${editingId}`, {method: 'PATCH', body: values})
    : await api('/api/assignments', {method: 'POST', body: values});
  if (!result.ok) {
    $('#form-message').textContent = result.data.error || 'Could not save assignment.';
    return;
  }
  stopEditing();
  await refresh();
});

// ---------- start ----------

api('/api/me')
  .then(({data}) => (data.logged_in ? showApp(data.email) : showAuth()))
  .catch(() => { showAuth(); $('#auth-message').textContent = 'Could not reach SeniorSync.'; });
