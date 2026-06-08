/**
 * chat.js – v4
 * Fix 1: Only @gmail.com allowed
 * Fix 2: Non-registered email → chat blocked, clear error shown
 */

let sessionId = null;
let isWaiting  = false;

const emailGate      = document.getElementById('emailGate');
const chatArea       = document.getElementById('chatArea');
const emailInput     = document.getElementById('emailInput');
const emailSubmitBtn = document.getElementById('emailSubmitBtn');
const emailError     = document.getElementById('emailError');
const messages       = document.getElementById('messages');
const msgInput       = document.getElementById('msgInput');
const sendBtn        = document.getElementById('sendBtn');
const resetBtn       = document.getElementById('resetBtn');

function scrollToBottom() {
  messages.scrollTop = messages.scrollHeight;
}

function renderMarkdown(text) {
  return text
    .replace(/\*\*(.*?)\*\*/g, '<strong>$1</strong>')
    .replace(/\*(.*?)\*/g, '<em>$1</em>');
}

function addMessage(role, text) {
  const wrap   = document.createElement('div');
  wrap.className = `msg ${role}`;
  const avatar = document.createElement('div');
  avatar.className = 'msg-avatar';
  avatar.textContent = role === 'bot' ? '🤖' : '👤';
  const bubble = document.createElement('div');
  bubble.className = 'bubble';
  bubble.innerHTML = renderMarkdown(text);
  wrap.appendChild(avatar);
  wrap.appendChild(bubble);
  messages.appendChild(wrap);
  scrollToBottom();
}

function showTyping() {
  const wrap = document.createElement('div');
  wrap.className = 'msg bot typing-indicator';
  wrap.id = 'typingIndicator';
  wrap.innerHTML = `<div class="msg-avatar">🤖</div>
    <div class="bubble"><div class="dots">
      <span></span><span></span><span></span>
    </div></div>`;
  messages.appendChild(wrap);
  scrollToBottom();
}

function removeTyping() {
  const ti = document.getElementById('typingIndicator');
  if (ti) ti.remove();
}

function setInputEnabled(enabled) {
  isWaiting          = !enabled;
  msgInput.disabled  = !enabled;
  sendBtn.disabled   = !enabled;
}

function resetAll() {
  sessionId = null;
  messages.innerHTML     = '';
  emailInput.value       = '';
  emailError.textContent = '';
  emailSubmitBtn.disabled = false;
  emailSubmitBtn.querySelector('span').textContent = "Let's go";
  chatArea.classList.add('hidden');
  emailGate.classList.remove('hidden');
  setInputEnabled(true);
  emailInput.focus();
}

window.addEventListener('load', () => { resetAll(); });

// ── Gmail-only validation ─────────────────────────────────────────────────
function validateEmail(email) {
  if (!email) return 'Please enter your Gmail address.';
  if (!email.includes('@')) return '⚠ Please enter a valid Gmail address (e.g. yourname@gmail.com)';
  if (!email.endsWith('@gmail.com')) return '⚠ Only Gmail addresses are allowed. Please use yourname@gmail.com';
  if (email.split('@')[0].length < 1) return '⚠ Please enter a valid Gmail address.';
  return null;
}

// ── Email submit ──────────────────────────────────────────────────────────
async function handleEmailSubmit() {
  const email = emailInput.value.trim().toLowerCase();
  emailError.textContent = '';

  const validationError = validateEmail(email);
  if (validationError) {
    emailError.textContent = validationError;
    emailInput.focus();
    return;
  }

  emailSubmitBtn.disabled = true;
  emailSubmitBtn.querySelector('span').textContent = 'Connecting…';

  try {
    const res  = await fetch('/api/start', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ email }),
    });
    const data = await res.json();

    if (!res.ok) {
      emailError.textContent = data.detail || 'Something went wrong.';
      emailSubmitBtn.disabled = false;
      emailSubmitBtn.querySelector('span').textContent = "Let's go";
      return;
    }

    // ── Account not found → stay on email screen, show error ─────────────
    if (data.stage === 'no_account') {
      emailError.textContent = `❌ No account found for ${email}. Please register on our store first.`;
      emailSubmitBtn.disabled = false;
      emailSubmitBtn.querySelector('span').textContent = "Let's go";
      sessionId = null;
      return;
    }

    // ── Account found → open chat ─────────────────────────────────────────
    sessionId = data.session_id;
    emailGate.classList.add('hidden');
    chatArea.classList.remove('hidden');
    addMessage('bot', data.message);
    setInputEnabled(true);
    msgInput.focus();

  } catch (err) {
    emailError.textContent = '🔴 Network error. Is the server running?';
    emailSubmitBtn.disabled = false;
    emailSubmitBtn.querySelector('span').textContent = "Let's go";
  }
}

// ── Chat send ─────────────────────────────────────────────────────────────
async function handleSend() {
  if (isWaiting) return;
  const text = msgInput.value.trim();
  if (!text) return;
  msgInput.value = '';
  addMessage('user', text);
  setInputEnabled(false);
  showTyping();
  try {
    const res  = await fetch('/api/chat', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ session_id: sessionId, message: text }),
    });
    const data = await res.json();
    removeTyping();
    addMessage('bot', !res.ok ? `⚠ ${data.detail || 'Error'}` : data.message);
    setInputEnabled(true);
    msgInput.focus();
  } catch {
    removeTyping();
    addMessage('bot', '🔴 Network error.');
    setInputEnabled(true);
  }
}

// ── Events ────────────────────────────────────────────────────────────────
emailSubmitBtn.addEventListener('click', handleEmailSubmit);
emailInput.addEventListener('keydown', e => { if (e.key === 'Enter') handleEmailSubmit(); });
sendBtn.addEventListener('click', handleSend);
msgInput.addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey) handleSend(); });
resetBtn.addEventListener('click', resetAll);
