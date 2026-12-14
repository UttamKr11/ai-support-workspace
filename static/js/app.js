const loginPanel = document.getElementById('loginPanel');
const loginForm = document.getElementById('loginForm');
const loginStatus = document.getElementById('loginStatus');
const appShell = document.getElementById('appShell');
const chat = document.getElementById('chat');
const form = document.getElementById('chatForm');
const question = document.getElementById('question');
const trace = document.getElementById('trace');
const sourceUsed = document.getElementById('sourceUsed');
const workspaceSelect = document.getElementById('workspaceSelect');
const uploadModal = document.getElementById('uploadModal');
const adminModal = document.getElementById('adminModal');

let currentUser = null;
let workspaceProfiles = [];
let currentWorkspace = null;
let editingUserId = null;

class ApiError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

function escapeHtml(value = '') {
  return String(value).replace(/[&<>'"]/g, (character) => ({
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    "'": '&#39;',
    '"': '&quot;',
  }[character]));
}

async function api(url, options = {}) {
  const response = await fetch(url, {
    credentials: 'same-origin',
    ...options,
  });
  let data = {};
  try {
    data = await response.json();
  } catch {
    data = {};
  }
  if (!response.ok) {
    if (response.status === 401 && !url.endsWith('/auth/login')) {
      showLogin('Your session expired. Sign in again.');
    }
    throw new ApiError(response.status, data.detail || 'Request failed');
  }
  return data;
}

function showLogin(message = '') {
  currentUser = null;
  currentWorkspace = null;
  uploadModal.classList.add('hidden');
  appShell.classList.add('hidden');
  loginPanel.classList.remove('hidden');
  loginStatus.textContent = message;
}

function resetChat() {
  chat.replaceChildren();
  const message = document.createElement('div');
  message.className = 'message assistant';
  const avatar = document.createElement('div');
  avatar.className = 'avatar';
  avatar.textContent = 'AI';
  const bubble = document.createElement('div');
  bubble.className = 'bubble';
  const title = document.createElement('strong');
  title.textContent = `How can I help with ${currentWorkspace.display_name}?`;
  const description = document.createElement('p');
  description.textContent = currentWorkspace.description;
  bubble.append(title, description);
  message.append(avatar, bubble);
  chat.append(message);
  renderTrace([]);
  sourceUsed.textContent = '—';
}

function renderWorkspace(workspace) {
  currentWorkspace = workspace;
  document.getElementById('workspaceTitle').textContent = workspace.display_name;
  document.getElementById('workspaceDescription').textContent = workspace.description;
  const examples = document.getElementById('examples');
  examples.replaceChildren();
  for (const sample of workspace.sample_questions) {
    const button = document.createElement('button');
    button.className = 'example';
    button.type = 'button';
    button.textContent = sample;
    button.addEventListener('click', () => askAgent(sample));
    examples.append(button);
  }
  question.placeholder = `Ask a ${workspace.display_name.toLowerCase()} question...`;
  resetChat();
}

function renderTrace(items = []) {
  trace.innerHTML = items.length
    ? items.map((item) => `<div class="trace-item">${escapeHtml(item)}</div>`).join('')
    : '<div class="empty">No trace.</div>';
}

function addMessage(role, text, source = '', citations = []) {
  const wrap = document.createElement('div');
  wrap.className = `message ${role}`;
  const safeCitations = citations.map((citation) => {
    let link = '';
    try {
      const url = new URL(citation.url);
      if (url.protocol === 'https:' || url.protocol === 'http:') {
        link = `<a href="${escapeHtml(url.href)}" target="_blank" rel="noopener">${escapeHtml(citation.title)}</a>`;
      }
    } catch {
      link = '';
    }
    return link || escapeHtml(citation.title);
  });
  const citationHtml = safeCitations.length
    ? `<div class="citations"><strong>Sources</strong><br>${safeCitations.join('<br>')}</div>`
    : '';
  wrap.innerHTML = `<div class="avatar">AI</div><div class="bubble">${escapeHtml(text).replace(/\n/g, '<br>')}${source ? `<div class="answer-source">Source: ${escapeHtml(source)}</div>` : ''}${citationHtml}</div>`;
  chat.appendChild(wrap);
  chat.scrollTop = chat.scrollHeight;
}

async function askAgent(value) {
  const questionText = value.trim();
  if (!questionText || !currentWorkspace) return;
  addMessage('user', questionText);
  question.value = '';
  renderTrace(['Running support workflow...']);
  sourceUsed.textContent = 'Running';
  const button = form.querySelector('button');
  button.disabled = true;
  try {
    const data = await api('/api/chat', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ question: questionText, workspace_id: currentWorkspace.id }),
    });
    addMessage('assistant', data.answer, data.source_used, data.citations || []);
    renderTrace(data.trace || []);
    sourceUsed.textContent = data.source_used;
  } catch (error) {
    addMessage('assistant', `Error: ${error.message}`);
    renderTrace(['Request failed']);
    sourceUsed.textContent = 'Error';
  } finally {
    button.disabled = false;
  }
}

function renderWorkspaceOptions() {
  const container = document.getElementById('userWorkspaceOptions');
  container.replaceChildren();
  for (const workspace of workspaceProfiles) {
    const label = document.createElement('label');
    label.className = 'workspace-option';
    const checkbox = document.createElement('input');
    checkbox.type = 'checkbox';
    checkbox.name = 'workspace_ids';
    checkbox.value = workspace.id;
    const text = document.createElement('span');
    text.textContent = workspace.display_name;
    label.append(checkbox, text);
    container.append(label);
  }
}

async function loadUsers() {
  const data = await api('/api/admin/users');
  const list = document.getElementById('userList');
  list.replaceChildren();
  for (const user of data.items) {
    const row = document.createElement('div');
    row.className = 'user-row';
    const details = document.createElement('span');
    const memberships = user.is_admin ? 'All workspaces' : user.workspace_ids.join(', ');
    details.textContent = `${user.username} (${user.tenant_id}) - ${memberships} - ${user.is_active ? 'active' : 'disabled'}`;
    row.append(details);
    if (!user.is_admin) {
      const actions = document.createElement('div');
      actions.className = 'user-actions';
      const edit = document.createElement('button');
      edit.type = 'button';
      edit.textContent = 'Edit access';
      edit.addEventListener('click', () => beginEditUser(user));
      actions.append(edit);
      const toggleStatus = document.createElement('button');
      toggleStatus.type = 'button';
      toggleStatus.textContent = user.is_active ? 'Disable' : 'Enable';
      toggleStatus.addEventListener('click', async () => {
        try {
          await api(`/api/admin/users/${encodeURIComponent(user.id)}`, {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ is_active: !user.is_active }),
          });
          await loadUsers();
          document.getElementById('userAdminStatus').textContent = user.is_active
            ? 'User disabled.'
            : 'User enabled.';
        } catch (error) {
          document.getElementById('userAdminStatus').textContent = error.message;
        }
      });
      actions.append(toggleStatus);
      row.append(actions);
    }
    list.append(row);
  }
}

function resetUserForm() {
  editingUserId = null;
  document.getElementById('createUserForm').reset();
  document.getElementById('newUsername').disabled = false;
  document.getElementById('newPassword').disabled = false;
  document.getElementById('newUsername').required = true;
  document.getElementById('newPassword').required = true;
  document.querySelector('#createUserForm button[type="submit"]').textContent = 'Create user';
}

function beginEditUser(user) {
  editingUserId = user.id;
  document.getElementById('newUsername').value = user.username;
  document.getElementById('newUsername').disabled = true;
  document.getElementById('newPassword').value = '';
  document.getElementById('newPassword').disabled = true;
  document.getElementById('newPassword').required = false;
  for (const checkbox of document.querySelectorAll('input[name="workspace_ids"]')) {
    checkbox.checked = user.workspace_ids.includes(checkbox.value);
  }
  document.querySelector('#createUserForm button[type="submit"]').textContent = 'Save workspace access';
  document.getElementById('userAdminStatus').textContent = `Editing access for ${user.username}.`;
}

async function startSession(user) {
  const data = await api('/api/workspaces');
  if (!data.items.length) {
    showLogin('Your account has no assigned workspaces. Ask an administrator for access.');
    return;
  }
  currentUser = user;
  workspaceProfiles = data.items;
  document.getElementById('signedInUser').textContent = user.username;
  const options = workspaceProfiles.map((workspace) => (
    `<option value="${escapeHtml(workspace.id)}">${escapeHtml(workspace.display_name)}</option>`
  )).join('');
  workspaceSelect.innerHTML = options;
  document.getElementById('openUpload').classList.toggle('hidden', !user.is_admin);
  document.getElementById('openUserAdmin').classList.toggle('hidden', !user.is_admin);
  loginPanel.classList.add('hidden');
  appShell.classList.remove('hidden');
  renderWorkspace(workspaceProfiles[0]);
  if (user.is_admin) {
    try {
      await loadUsers();
      renderWorkspaceOptions();
    } catch (error) {
      document.getElementById('userAdminStatus').textContent = error.message;
    }
  }
}

loginForm.addEventListener('submit', async (event) => {
  event.preventDefault();
  loginStatus.textContent = 'Signing in...';
  const username = document.getElementById('username').value;
  const password = document.getElementById('password').value;
  try {
    const data = await api('/api/auth/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username, password }),
    });
    document.getElementById('password').value = '';
    await startSession(data.user);
  } catch (error) {
    loginStatus.textContent = error.status === 503
      ? 'Authentication is not configured. Set the JWT secret and bootstrap administrator credentials in the environment.'
      : error.message;
  }
});

document.getElementById('logoutButton').addEventListener('click', async () => {
  try {
    await api('/api/auth/logout', { method: 'POST' });
  } finally {
    showLogin('You have signed out.');
  }
});

workspaceSelect.addEventListener('change', () => {
  const workspace = workspaceProfiles.find((item) => item.id === workspaceSelect.value);
  if (workspace) renderWorkspace(workspace);
});

form.addEventListener('submit', (event) => {
  event.preventDefault();
  askAgent(question.value);
});

document.getElementById('openUpload').addEventListener('click', () => {
  if (currentUser && currentUser.is_admin) uploadModal.classList.remove('hidden');
});
document.getElementById('closeUpload').addEventListener('click', () => uploadModal.classList.add('hidden'));
document.getElementById('openUserAdmin').addEventListener('click', async () => {
  resetUserForm();
  adminModal.classList.remove('hidden');
  document.getElementById('userAdminStatus').textContent = '';
  try {
    await loadUsers();
    renderWorkspaceOptions();
  } catch (error) {
    document.getElementById('userAdminStatus').textContent = error.message;
  }
});
document.getElementById('closeAdmin').addEventListener('click', () => adminModal.classList.add('hidden'));

document.getElementById('createUserForm').addEventListener('submit', async (event) => {
  event.preventDefault();
  const workspaceIds = [...document.querySelectorAll('input[name="workspace_ids"]:checked')]
    .map((input) => input.value);
  const statusBox = document.getElementById('userAdminStatus');
  try {
    if (editingUserId) {
      await api(`/api/admin/users/${encodeURIComponent(editingUserId)}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ workspace_ids: workspaceIds }),
      });
      statusBox.textContent = 'Workspace access updated.';
    } else {
      await api('/api/admin/users', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
        username: document.getElementById('newUsername').value,
        password: document.getElementById('newPassword').value,
        workspace_ids: workspaceIds,
        }),
      });
      statusBox.textContent = 'User created.';
    }
    resetUserForm();
    await loadUsers();
  } catch (error) {
    statusBox.textContent = error.message;
  }
});

document.getElementById('uploadBtn').addEventListener('click', async () => {
  const file = document.getElementById('fileInput').files[0];
  const statusBox = document.getElementById('uploadStatus');
  if (!file) {
    statusBox.textContent = 'Choose a file first.';
    return;
  }
  statusBox.textContent = 'Indexing document...';
  const formData = new FormData();
  formData.append('file', file);
  try {
    const data = await api(`/api/workspaces/${encodeURIComponent(currentWorkspace.id)}/documents`, {
      method: 'POST',
      body: formData,
    });
    statusBox.textContent = `Indexed ${data.file}: ${data.chunks} chunks.`;
  } catch (error) {
    statusBox.textContent = `Error: ${error.message}`;
  }
});

async function restoreSession() {
  try {
    const data = await api('/api/auth/me');
    await startSession(data.user);
  } catch (error) {
    showLogin(error.status === 503
      ? 'Authentication is not configured. Set the JWT secret and bootstrap administrator credentials in the environment.'
      : '');
  }
}

restoreSession();
