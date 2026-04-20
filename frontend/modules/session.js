/** @description Session CRUD: list, open, create, and delete sessions. */

import { el, escHtml, statusBadge } from './utils.js';
import {
  API, currentSessionId, currentSessionStatus,
  setCurrentSessionId, setCurrentSessionStatus, setStreamingBubble, setFileTree,
} from './state.js';
import { showDialog, askForUsername } from './dialog.js';
import {
  appendMsg, setRunning, setChatSessionActive,
  renderMessage, connectSSE, closeEventSource,
} from './chat.js';
import { showVncFrame, showVncPlaceholder } from './vnc.js';
import { loadFiles, renderFileTree } from './files.js';

export async function loadSessions() {
  try {
    const res = await fetch(`${API}/api/v1/sessions`);
    if (!res.ok) return;
    const list = await res.json();
    const cont = el('session-list');
    cont.innerHTML = '';

    if (!list.length) {
      cont.innerHTML = '<div class="empty-state">No sessions yet.<br>Click "+ New Task" to get started.</div>';
      return;
    }

    list.forEach(s => {
      const div = document.createElement('div');
      div.className = 'session-item' + (s.id === currentSessionId ? ' active' : '');
      div.dataset.id = s.id;
      div.setAttribute('role', 'listitem');
      const userTag = s.username ? `<span class="s-username">@${escHtml(s.username)}</span>` : '';
      div.innerHTML = `
        <div class="s-row">
          <div class="s-title">${escHtml(s.title || 'Untitled session')}</div>
          <button class="s-delete" title="Delete session" aria-label="Delete session">\u00D7</button>
        </div>
        <div class="s-meta">${statusBadge(s.status)}${userTag}</div>
        <div class="s-meta">${new Date(s.updated_at).toLocaleString()}</div>
      `;
      div.addEventListener('click', (e) => {
        if (!e.target.classList.contains('s-delete')) openSession(s.id);
      });
      div.querySelector('.s-delete').addEventListener('click', (e) => {
        e.stopPropagation();
        deleteSession(s.id);
      });
      cont.appendChild(div);
    });

    if (currentSessionId) {
      const cur = list.find(s => s.id === currentSessionId);
      if (cur) el('chat-title-text').textContent = cur.title || 'Untitled session';
    }
  } catch {}
}

export async function openSession(sessionId) {
  if (currentSessionId === sessionId) {
    el('layout').classList.remove('sidebar-open');
    return;
  }

  el('layout').classList.remove('sidebar-open');

  try {
    await fetch(`${API}/api/v1/sessions/${sessionId}/activate`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ reset_display: false }),
    });
  } catch {
    appendMsg('msg-error', 'Failed to activate session.');
    return;
  }

  setCurrentSessionId(sessionId);
  document.querySelectorAll('.session-item').forEach(d =>
    d.classList.toggle('active', d.dataset.id === sessionId)
  );

  try {
    const res = await fetch(`${API}/api/v1/sessions/${sessionId}`);
    if (!res.ok) throw new Error();
    const session = await res.json();

    setCurrentSessionStatus(session.status);
    setStreamingBubble(null);
    el('chat-messages').innerHTML = '';
    el('chat-title-text').textContent = session.title || 'Untitled session';
    setChatSessionActive(true);
    el('msg-input').disabled = false;
    el('btn-send').disabled = false;

    try {
      const msgsRes = await fetch(`${API}/api/v1/sessions/${sessionId}/messages`);
      if (msgsRes.ok) {
        const messages = await msgsRes.json();
        messages.forEach(m => renderMessage(m));
      }
    } catch {}

    closeEventSource();
    setRunning(session.status === 'running');
    if (session.status === 'running') connectSSE(sessionId);

    showVncFrame();
    setFileTree({});
    loadFiles();
    await loadSessions();
  } catch {
    appendMsg('msg-error', 'Failed to load session.');
  }
}

export async function newSession() {
  let username = null;

  if (currentSessionId) {
    let currentUsername = null;
    try {
      const res = await fetch(`${API}/api/v1/sessions/${currentSessionId}`);
      if (res.ok) {
        const sess = await res.json();
        currentUsername = sess.username;
      }
    } catch {}

    if (currentUsername) {
      const choice = await showDialog({
        title: 'New Session',
        message: `You are currently working as "${currentUsername}". Continue with the same user or create a new one?`,
        buttons: [
          { label: `Continue as ${currentUsername}`, value: 'continue', style: 'primary' },
          { label: 'New User', value: 'new', style: '' },
        ],
      });
      if (choice.action === 'cancel') return;
      if (choice.action === 'continue') {
        username = currentUsername;
      } else {
        username = await askForUsername();
        if (!username) return;
      }
    } else {
      username = await askForUsername();
      if (!username) return;
    }
  } else {
    username = await askForUsername();
    if (!username) return;
  }

  try {
    const body = {};
    if (username) body.username = username;

    const res = await fetch(`${API}/api/v1/sessions`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.detail || 'Failed to create session.');
    }
    const session = await res.json();

    await fetch(`${API}/api/v1/sessions/${session.id}/activate`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ reset_display: false }),
    });

    closeEventSource();
    setCurrentSessionId(session.id);
    setCurrentSessionStatus('active');
    setStreamingBubble(null);
    el('chat-messages').innerHTML = '';
    el('chat-title-text').textContent = session.title || 'Untitled session';
    setChatSessionActive(true);
    el('msg-input').disabled = false;
    el('btn-send').disabled = false;
    setRunning(false);
    showVncFrame();
    setFileTree({});
    loadFiles();
    await loadSessions();
  } catch (e) {
    appendMsg('msg-error', e.message || 'Failed to create session.');
  }
}

export async function deleteSession(sessionId) {
  let username = null;
  try {
    const r = await fetch(`${API}/api/v1/sessions/${sessionId}`);
    if (r.ok) {
      const sess = await r.json();
      username = sess.username;
    }
  } catch {}

  let deleteUser = false;

  if (username) {
    const step1 = await showDialog({
      title: 'Delete Session',
      message: `This session belongs to user "${username}". What would you like to do?`,
      buttons: [
        { label: 'Delete Session Only', value: 'session', style: 'primary' },
        { label: 'Delete User Too', value: 'user', style: '' },
      ],
    });
    if (step1.action === 'cancel') return;
    deleteUser = (step1.action === 'user');
  } else {
    const step1 = await showDialog({
      title: 'Delete Session',
      message: 'Delete this session? This cannot be undone.',
      buttons: [
        { label: 'Delete', value: 'delete', style: 'primary' },
      ],
    });
    if (step1.action === 'cancel') return;
  }

  if (deleteUser && username) {
    try {
      const listRes = await fetch(`${API}/api/v1/sessions`);
      if (listRes.ok) {
        const allSessions = await listRes.json();
        const linked = allSessions.filter(s => s.username === username && s.id !== sessionId);
        if (linked.length > 0) {
          const step2 = await showDialog({
            title: 'Warning',
            message: `There ${linked.length === 1 ? 'is' : 'are'} ${linked.length} other session${linked.length === 1 ? '' : 's'} linked to user "${username}". Deleting the user will also delete ${linked.length === 1 ? 'that session' : 'all those sessions'}.`,
            buttons: [
              { label: 'Delete All', value: 'confirm', style: 'primary' },
            ],
          });
          if (step2.action === 'cancel') return;
        }
      }
    } catch {}
  }

  try {
    const url = deleteUser
      ? `${API}/api/v1/sessions/${sessionId}?delete_user=true`
      : `${API}/api/v1/sessions/${sessionId}`;
    const res = await fetch(url, { method: 'DELETE' });
    if (!res.ok) throw new Error();

    if (deleteUser || currentSessionId === sessionId) {
      const deletedCurrent = currentSessionId === sessionId ||
        (deleteUser && username && currentSessionId);

      if (deletedCurrent) {
        let currentGone = (currentSessionId === sessionId);
        if (!currentGone && deleteUser && currentSessionId) {
          try {
            const check = await fetch(`${API}/api/v1/sessions/${currentSessionId}`);
            if (!check.ok) currentGone = true;
          } catch { currentGone = true; }
        }
        if (currentGone) {
          setCurrentSessionId(null);
          setCurrentSessionStatus(null);
          closeEventSource();
          el('chat-messages').innerHTML = '';
          el('chat-title-text').textContent = '';
          el('btn-stop').style.display = 'none';
          el('msg-input').disabled = true;
          el('btn-send').disabled = true;
          setChatSessionActive(false);
          showVncPlaceholder();
          setFileTree({});
          renderFileTree();
        }
      }
    }
    await loadSessions();
  } catch {
    appendMsg('msg-error', 'Failed to delete session.');
  }
}
