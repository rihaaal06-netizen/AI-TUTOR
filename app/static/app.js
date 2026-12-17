"use strict";

/* Sage Tutor frontend: auth, chat history, and tutor messages. */

const TOKEN_KEY = "sage_tutor_token";
const MAX_MESSAGE_LENGTH = 4000;

const els = {};
const state = {
  token: null,
  user: null,
  messages: [],
  busy: false,
  authBusy: false,
  mode: "login",
  session: 0,
};

function readStoredToken() {
  try {
    return window.localStorage.getItem(TOKEN_KEY);
  } catch (_error) {
    return null;
  }
}

function storeToken(token) {
  try {
    window.localStorage.setItem(TOKEN_KEY, token);
  } catch (_error) {
    /* The session still works in memory when storage is blocked. */
  }
}

function removeStoredToken() {
  try {
    window.localStorage.removeItem(TOKEN_KEY);
  } catch (_error) {
    /* Ignore blocked storage. */
  }
}

state.token = readStoredToken();

/* --------------------------------------------------------------------------
   Element lookup and events
   -------------------------------------------------------------------------- */

function cacheElements() {
  const byId = (id) => document.getElementById(id);

  els.boot = byId("boot-screen");
  els.authView = byId("auth-view");
  els.appView = byId("app-view");

  els.authForm = byId("auth-form");
  els.authEyebrow = byId("auth-eyebrow");
  els.authTitle = byId("auth-title");
  els.authSubtitle = byId("auth-subtitle");
  els.authSubmit = byId("auth-submit");
  els.authSubmitLabel = byId("auth-submit-label");
  els.authError = byId("auth-error");
  els.authTabs = Array.from(document.querySelectorAll(".auth-tab"));
  els.username = byId("username");
  els.usernameHint = byId("username-hint");
  els.password = byId("password");
  els.passwordHint = byId("password-hint");
  els.passwordToggle = byId("password-toggle");
  els.confirmField = byId("confirm-field");
  els.confirmPassword = byId("confirm-password");

  els.userAvatar = byId("user-avatar");
  els.userName = byId("user-name");
  els.logoutBtn = byId("logout-btn");
  els.newChatBtn = byId("new-chat-btn");
  els.statusPill = byId("status-pill");
  els.statusText = byId("status-text");

  els.chatScroll = byId("chat-scroll");
  els.emptyState = byId("empty-state");
  els.messages = byId("messages");
  els.chatForm = byId("chat-form");
  els.chatError = byId("chat-error");
  els.messageInput = byId("message-input");
  els.sendBtn = byId("send-btn");
  els.suggestionCards = Array.from(document.querySelectorAll(".suggestion-card"));
}

function bindEvents() {
  els.authTabs.forEach((tab, index) => {
    tab.addEventListener("click", () => {
      if (!state.authBusy) setMode(tab.dataset.mode || "login");
    });
    tab.addEventListener("keydown", (event) => {
      if (event.key !== "ArrowRight" && event.key !== "ArrowLeft") return;
      event.preventDefault();
      const step = event.key === "ArrowRight" ? 1 : els.authTabs.length - 1;
      const next = els.authTabs[(index + step) % els.authTabs.length];
      setMode(next.dataset.mode || "login");
      next.focus();
    });
  });

  els.authForm.addEventListener("submit", handleAuthSubmit);
  els.passwordToggle.addEventListener("click", () => {
    setPasswordVisibility(els.password.type === "password");
  });

  [els.username, els.password, els.confirmPassword].forEach((input) => {
    input.addEventListener("input", hideAuthError);
  });

  els.logoutBtn.addEventListener("click", logout);
  els.newChatBtn.addEventListener("click", startNewChat);

  els.chatForm.addEventListener("submit", (event) => {
    event.preventDefault();
    if (!state.busy) sendMessage(els.messageInput.value);
  });

  els.messageInput.addEventListener("input", () => {
    autoResizeComposer();
    updateSendButton();
    hideChatError();
  });

  els.messageInput.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      if (!state.busy) sendMessage(els.messageInput.value);
    }
  });

  els.suggestionCards.forEach((card) => {
    card.addEventListener("click", () => {
      if (!state.busy) sendMessage(card.dataset.prompt || "");
    });
  });
}

/* --------------------------------------------------------------------------
   API helper
   -------------------------------------------------------------------------- */

function extractErrorMessage(data) {
  if (!data) return "";
  const detail = data.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail
      .map((item) => (typeof item === "string" ? item : item && item.msg) || "")
      .filter(Boolean)
      .join(" ");
  }
  return "";
}

async function api(path, options = {}) {
  const method = options.method || "GET";
  const useAuth = options.auth !== false;
  const headers = { Accept: "application/json" };

  if (options.body !== undefined) headers["Content-Type"] = "application/json";
  if (useAuth && state.token) headers.Authorization = `Bearer ${state.token}`;

  let response;
  try {
    response = await fetch(path, {
      method,
      headers,
      body: options.body === undefined ? undefined : JSON.stringify(options.body),
    });
  } catch (_error) {
    const error = new Error("Cannot reach the server. Check that it is running, then try again.");
    error.status = 0;
    throw error;
  }

  let data = null;
  if (response.status !== 204) {
    try {
      data = await response.json();
    } catch (_error) {
      data = null;
    }
  }

  if (!response.ok) {
    const error = new Error(extractErrorMessage(data) || `Request failed (${response.status}).`);
    error.status = response.status;

    if (response.status === 401 && useAuth) {
      clearSession();
      showAuth();
      setMode("login");
      showAuthError("Your session ended. Please log in again.");
    }
    throw error;
  }

  return data;
}

/* --------------------------------------------------------------------------
   View switching
   -------------------------------------------------------------------------- */

function clearSession() {
  state.token = null;
  state.user = null;
  removeStoredToken();
}

function showAuth() {
  state.session += 1;
  state.busy = false;
  state.messages = [];

  els.boot.hidden = true;
  els.appView.hidden = true;
  els.authView.hidden = false;

  els.messages.innerHTML = "";
  els.emptyState.hidden = false;
  els.messageInput.value = "";
  els.messageInput.style.height = "";
  els.messages.setAttribute("aria-busy", "false");
  hideChatError();
  setBusy(false);
}

function showApp() {
  state.session += 1;

  els.boot.hidden = true;
  els.authView.hidden = true;
  els.appView.hidden = false;

  els.authError.hidden = true;
  els.authError.textContent = "";

  const username = state.user && state.user.username ? state.user.username : "student";
  els.userName.textContent = username;
  els.userAvatar.textContent = username.charAt(0).toUpperCase();

  els.messages.innerHTML = "";
  els.emptyState.hidden = false;
  els.messageInput.value = "";
  hideChatError();
  state.busy = false;
  setBusy(false);
  autoResizeComposer();
  setTutorStatus("checking", "Checking...", "Checking tutor status");

  loadHealth();
  loadHistory();
}

function logout() {
  clearSession();
  showAuth();
  setMode("login");
  els.username.focus();
}

/* --------------------------------------------------------------------------
   Auth form
   -------------------------------------------------------------------------- */

function setMode(mode) {
  state.mode = mode === "register" ? "register" : "login";
  const isRegister = state.mode === "register";

  els.authTabs.forEach((tab) => {
    const active = tab.dataset.mode === state.mode;
    tab.classList.toggle("is-active", active);
    tab.setAttribute("aria-selected", active ? "true" : "false");
    tab.tabIndex = active ? 0 : -1;
  });

  els.authEyebrow.textContent = isRegister ? "Start learning" : "Welcome back";
  els.authTitle.textContent = isRegister ? "Create your study space" : "Log in to keep learning";
  els.authSubtitle.textContent = isRegister
    ? "One account keeps your questions, answers, and progress together."
    : "Pick up where you left off. Your tutor is ready.";
  els.usernameHint.hidden = !isRegister;
  els.passwordHint.hidden = !isRegister;
  els.confirmField.hidden = !isRegister;
  els.confirmPassword.required = isRegister;
  els.password.autocomplete = isRegister ? "new-password" : "current-password";
  els.authSubmitLabel.textContent = isRegister ? "Create account" : "Log in";

  hideAuthError();
  setPasswordVisibility(false);
}

function setPasswordVisibility(visible) {
  els.password.type = visible ? "text" : "password";
  els.passwordToggle.textContent = visible ? "Hide" : "Show";
  els.passwordToggle.setAttribute("aria-label", visible ? "Hide password" : "Show password");
}

function showAuthError(message) {
  els.authError.textContent = message;
  els.authError.hidden = false;
}

function hideAuthError() {
  els.authError.hidden = true;
  els.authError.textContent = "";
}

function setAuthBusy(busy) {
  state.authBusy = busy;
  const isRegister = state.mode === "register";

  els.authSubmit.disabled = busy;
  els.authSubmit.classList.toggle("is-loading", busy);
  els.authSubmitLabel.textContent = busy
    ? isRegister
      ? "Creating account..."
      : "Logging in..."
    : isRegister
      ? "Create account"
      : "Log in";
  els.authTabs.forEach((tab) => {
    tab.disabled = busy;
  });
}

function validateAuthForm(username, password) {
  if (!username) return "Enter your username.";

  if (state.mode === "register") {
    if (!/^[A-Za-z0-9_.-]{3,30}$/.test(username)) {
      return "Username must be 3-30 letters, numbers, dots, dashes, or underscores.";
    }
    if (password.length < 8) return "Password must be at least 8 characters.";
    if (new TextEncoder().encode(password).length > 72) {
      return "Password is too long. Use at most 72 bytes.";
    }
    if (password !== els.confirmPassword.value) return "Passwords do not match.";
  } else if (!password) {
    return "Enter your password.";
  }

  return "";
}

async function handleAuthSubmit(event) {
  event.preventDefault();
  if (state.authBusy) return;

  hideAuthError();
  const username = els.username.value.trim();
  const password = els.password.value;
  const validationError = validateAuthForm(username, password);

  if (validationError) {
    showAuthError(validationError);
    return;
  }

  setAuthBusy(true);
  try {
    const endpoint = state.mode === "register" ? "/api/auth/register" : "/api/auth/login";
    const data = await api(endpoint, {
      method: "POST",
      body: { username, password },
      auth: false,
    });

    state.token = data.access_token;
    state.user = data.user;
    storeToken(data.access_token);
    els.authForm.reset();
    setPasswordVisibility(false);
    setAuthBusy(false);
    showApp();
  } catch (error) {
    setAuthBusy(false);
    showAuthError(error.message);
  }
}

/* --------------------------------------------------------------------------
   Tutor status and history
   -------------------------------------------------------------------------- */

function setTutorStatus(kind, text, title) {
  els.statusPill.classList.toggle("is-warn", kind === "warn");
  els.statusPill.classList.toggle("is-offline", kind === "offline");
  els.statusText.textContent = text;
  els.statusPill.title = title || "";
}

async function loadHealth() {
  const session = state.session;
  try {
    const health = await api("/api/health", { auth: false });
    if (session !== state.session) return;

    if (health.gemini_configured) {
      const cacheLabel = health.cache === "redis" ? "Redis cache" : "in-memory cache";
      setTutorStatus("ok", "Tutor online", `Gemini model: ${health.model} | Cache: ${cacheLabel}`);
    } else {
      setTutorStatus(
        "warn",
        "Setup needed",
        "Add GEMINI_API_KEY to the server .env file, then restart the server."
      );
    }
  } catch (_error) {
    if (session !== state.session) return;
    setTutorStatus("offline", "Offline", "Cannot reach the server.");
  }
}

async function loadHistory() {
  const session = state.session;
  els.messages.innerHTML = "";
  els.emptyState.hidden = true;

  const loading = document.createElement("p");
  loading.className = "history-loading";
  loading.textContent = "Loading your chat...";
  els.messages.appendChild(loading);

  try {
    const data = await api("/api/chat/history");
    if (session !== state.session) return;

    els.messages.innerHTML = "";
    state.messages = Array.isArray(data.messages) ? data.messages : [];

    if (state.messages.length === 0) {
      els.emptyState.hidden = false;
      return;
    }

    els.emptyState.hidden = true;
    state.messages.forEach((message) => {
      appendMessage(message.role, message.content, {
        animate: false,
        messageId: message.id,
      });
    });
    scrollToBottom(false);
  } catch (error) {
    if (session !== state.session || error.status === 401) return;
    els.messages.innerHTML = "";
    els.emptyState.hidden = false;
    showChatError(error.message);
  }
}

/* --------------------------------------------------------------------------
   Composer
   -------------------------------------------------------------------------- */

function autoResizeComposer() {
  const input = els.messageInput;
  input.style.height = "auto";
  input.style.height = `${Math.max(42, Math.min(input.scrollHeight, 180))}px`;
}

function updateSendButton() {
  const hasText = els.messageInput.value.trim().length > 0;
  els.sendBtn.disabled = state.busy || !hasText;
  els.newChatBtn.disabled = state.busy;
  els.suggestionCards.forEach((card) => {
    card.disabled = state.busy;
  });
}

function setBusy(busy) {
  state.busy = busy;
  els.messageInput.disabled = busy;
  els.messages.setAttribute("aria-busy", busy ? "true" : "false");
  els.messages.querySelectorAll(".edit-question-btn").forEach((button) => {
    button.disabled = busy;
  });
  updateSendButton();
}

function showChatError(message) {
  els.chatError.textContent = message;
  els.chatError.hidden = false;
}

function hideChatError() {
  els.chatError.hidden = true;
  els.chatError.textContent = "";
}

function scrollToBottom(smooth) {
  window.requestAnimationFrame(() => {
    els.chatScroll.scrollTo({
      top: els.chatScroll.scrollHeight,
      behavior: smooth ? "smooth" : "auto",
    });
  });
}

async function startNewChat() {
  if (state.busy || !state.token) return;

  if (state.messages.length === 0) {
    hideChatError();
    els.messageInput.value = "";
    autoResizeComposer();
    updateSendButton();
    els.messageInput.focus();
    return;
  }

  const confirmed = window.confirm("Start a new chat? This clears your current chat history.");
  if (!confirmed) return;

  const session = state.session;
  els.newChatBtn.disabled = true;

  try {
    await api("/api/chat/history", { method: "DELETE" });
    if (session !== state.session) return;

    state.messages = [];
    els.messages.innerHTML = "";
    els.emptyState.hidden = false;
    hideChatError();
    els.messageInput.value = "";
    autoResizeComposer();
    scrollToBottom(false);
    els.messageInput.focus();
  } catch (error) {
    if (session !== state.session || error.status === 401) return;
    showChatError(error.message);
  } finally {
    if (session === state.session) updateSendButton();
  }
}

async function sendMessage(rawText) {
  const text = String(rawText || "").trim();
  if (!text || state.busy || !state.token) return;

  if (text.length > MAX_MESSAGE_LENGTH) {
    showChatError(`Question must be ${MAX_MESSAGE_LENGTH} characters or fewer.`);
    return;
  }

  const session = state.session;
  hideChatError();
  els.messageInput.value = "";
  autoResizeComposer();
  setBusy(true);

  els.emptyState.hidden = true;
  state.messages.push({ role: "user", content: text });
  const userRow = appendMessage("user", text, { animate: true });
  const typingRow = appendTypingIndicator();
  scrollToBottom(true);

  try {
    const data = await api("/api/chat", {
      method: "POST",
      body: { message: text },
    });
    if (session !== state.session) return;

    typingRow.remove();
    if (data.user_message) {
      state.messages[state.messages.length - 1] = {
        id: data.user_message.id,
        role: "user",
        content: data.user_message.content,
      };
      attachEditButton(userRow, data.user_message.id);
    }
    state.messages.push({ id: data.assistant_message.id, role: "assistant", content: data.answer });
    appendMessage("assistant", data.answer, {
      animate: true,
      cached: Boolean(data.cached),
      messageId: data.assistant_message.id,
    });
    scrollToBottom(true);
  } catch (error) {
    if (session !== state.session) return;

    typingRow.remove();
    if (error.status === 401) return;

    userRow.remove();
    if (state.messages.length && state.messages[state.messages.length - 1].role === "user") {
      state.messages.pop();
    }

    els.messageInput.value = text;
    autoResizeComposer();
    if (state.messages.length === 0) els.emptyState.hidden = false;

    if (error.status === 503) {
      setTutorStatus("warn", "Setup needed", error.message);
    }
    showChatError(error.message);
  } finally {
    if (session === state.session) {
      setBusy(false);
      els.messageInput.focus();
    }
  }
}

/* --------------------------------------------------------------------------
   Message rendering
   -------------------------------------------------------------------------- */

function userInitial() {
  const username = state.user && state.user.username ? state.user.username.trim() : "";
  return username ? username.charAt(0).toUpperCase() : "S";
}

function appendMessage(role, content, options = {}) {
  const isAssistant = role === "assistant";

  const row = document.createElement("article");
  row.className = `message ${isAssistant ? "assistant" : "user"}`;
  if (options.animate === false) row.classList.add("no-animation");

  const avatar = document.createElement("div");
  avatar.className = "message-avatar";
  avatar.setAttribute("aria-hidden", "true");
  if (isAssistant) {
    avatar.innerHTML = '<svg class="icon"><use href="#icon-spark"></use></svg>';
  } else {
    avatar.textContent = userInitial();
  }

  const body = document.createElement("div");
  body.className = "message-body";

  const meta = document.createElement("div");
  meta.className = "message-meta";

  const name = document.createElement("span");
  name.textContent = isAssistant ? "Sage" : "You";
  meta.appendChild(name);

  if (isAssistant && options.cached) {
    const badge = document.createElement("span");
    badge.className = "cache-badge";
    badge.textContent = "Cached";
    badge.title = "This answer was served from the cache.";
    meta.appendChild(badge);
  }

  const bubble = document.createElement("div");
  bubble.className = "bubble";
  if (isAssistant) {
    bubble.innerHTML = renderMarkdown(content);
  } else {
    bubble.textContent = content;
  }

  body.append(meta, bubble);
  row.append(avatar, body);

  if (!isAssistant && options.messageId != null) {
    attachEditButton(row, options.messageId);
  }

  els.messages.appendChild(row);
  return row;
}

function attachEditButton(row, messageId) {
  row.dataset.messageId = String(messageId);
  const meta = row.querySelector(".message-meta");
  if (!meta || row.querySelector(".edit-question-btn")) return;

  const editBtn = document.createElement("button");
  editBtn.type = "button";
  editBtn.className = "edit-question-btn";
  editBtn.textContent = "Edit";
  editBtn.title = "Edit this question and get a new answer";
  editBtn.setAttribute("aria-label", "Edit this question");
  editBtn.addEventListener("click", () => {
    if (state.busy) return;
    beginEditQuestion(row, messageId);
  });
  meta.appendChild(editBtn);
}

function beginEditQuestion(row, messageId) {
  const index = state.messages.findIndex((item) => item.id === messageId);
  if (index === -1 || state.messages[index].role !== "user") return;
  if (row.classList.contains("is-editing")) return;

  const original = state.messages[index].content;
  const body = row.querySelector(".message-body");
  const bubble = row.querySelector(".bubble");
  if (!body || !bubble) return;

  row.classList.add("is-editing");
  const editBtn = row.querySelector(".edit-question-btn");
  if (editBtn) editBtn.hidden = true;

  const editor = document.createElement("div");
  editor.className = "edit-question";

  const textarea = document.createElement("textarea");
  textarea.className = "edit-question-input";
  textarea.value = original;
  textarea.maxLength = MAX_MESSAGE_LENGTH;
  textarea.rows = 3;
  textarea.setAttribute("aria-label", "Edit your question");

  const actions = document.createElement("div");
  actions.className = "edit-question-actions";

  const cancelBtn = document.createElement("button");
  cancelBtn.type = "button";
  cancelBtn.className = "btn edit-cancel-btn";
  cancelBtn.textContent = "Cancel";

  const saveBtn = document.createElement("button");
  saveBtn.type = "button";
  saveBtn.className = "btn btn-primary edit-save-btn";
  saveBtn.textContent = "Save and ask again";

  actions.append(cancelBtn, saveBtn);
  editor.append(textarea, actions);
  body.replaceChild(editor, bubble);

  const closeEditor = () => {
    row.classList.remove("is-editing");
    if (editBtn) editBtn.hidden = false;
    if (editor.parentNode === body) body.replaceChild(bubble, editor);
  };

  const submitEdit = () => {
    if (state.busy) return;
    const text = textarea.value.trim();
    if (!text) {
      showChatError("Type a question first.");
      textarea.focus();
      return;
    }
    if (text.length > MAX_MESSAGE_LENGTH) {
      showChatError(`Question must be ${MAX_MESSAGE_LENGTH} characters or fewer.`);
      return;
    }
    if (text === original) {
      closeEditor();
      return;
    }
    saveEditedQuestion(row, messageId, text, closeEditor);
  };

  cancelBtn.addEventListener("click", closeEditor);
  saveBtn.addEventListener("click", submitEdit);
  textarea.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      event.preventDefault();
      closeEditor();
    } else if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      submitEdit();
    }
  });

  textarea.focus();
  textarea.setSelectionRange(original.length, original.length);
}

async function saveEditedQuestion(row, messageId, text, closeEditor) {
  const index = state.messages.findIndex((item) => item.id === messageId);
  if (index === -1 || state.busy || !state.token) return;

  const session = state.session;
  const originalContent = state.messages[index].content;
  const removedAfter = state.messages.slice(index + 1);

  hideChatError();
  closeEditor();

  const bubble = row.querySelector(".bubble");
  if (bubble) bubble.textContent = text;

  let next = row.nextElementSibling;
  while (next) {
    const after = next.nextElementSibling;
    next.remove();
    next = after;
  }

  state.messages[index] = { ...state.messages[index], content: text };
  state.messages.length = index + 1;

  setBusy(true);
  const typingRow = appendTypingIndicator();
  scrollToBottom(true);

  try {
    const data = await api(`/api/chat/messages/${messageId}`, {
      method: "PATCH",
      body: { message: text },
    });
    if (session !== state.session) return;

    typingRow.remove();
    state.messages[index] = {
      id: data.user_message.id,
      role: "user",
      content: data.user_message.content,
    };
    state.messages.push({
      id: data.assistant_message.id,
      role: "assistant",
      content: data.answer,
    });
    appendMessage("assistant", data.answer, {
      animate: true,
      cached: Boolean(data.cached),
      messageId: data.assistant_message.id,
    });
    scrollToBottom(true);
  } catch (error) {
    if (session !== state.session) return;

    typingRow.remove();
    if (error.status === 401) return;

    // Put the earlier conversation back so the user does not lose it.
    state.messages[index] = { ...state.messages[index], content: originalContent };
    state.messages.length = index + 1;
    const restoredBubble = row.querySelector(".bubble");
    if (restoredBubble) restoredBubble.textContent = originalContent;
    removedAfter.forEach((message) => {
      state.messages.push(message);
      appendMessage(message.role, message.content, {
        animate: false,
        messageId: message.id,
      });
    });

    if (error.status === 503) {
      setTutorStatus("warn", "Setup needed", error.message);
    }
    showChatError(error.message);
  } finally {
    if (session === state.session) {
      setBusy(false);
      els.messageInput.focus();
    }
  }
}

function appendTypingIndicator() {
  const row = document.createElement("article");
  row.className = "message assistant";

  const avatar = document.createElement("div");
  avatar.className = "message-avatar";
  avatar.setAttribute("aria-hidden", "true");
  avatar.innerHTML = '<svg class="icon"><use href="#icon-spark"></use></svg>';

  const body = document.createElement("div");
  body.className = "message-body";

  const meta = document.createElement("div");
  meta.className = "message-meta";
  const name = document.createElement("span");
  name.textContent = "Sage";
  meta.appendChild(name);

  const bubble = document.createElement("div");
  bubble.className = "bubble typing-bubble";
  bubble.title = "Sage is thinking";

  const label = document.createElement("span");
  label.className = "sr-only";
  label.textContent = "Sage is thinking...";

  const dots = document.createElement("span");
  dots.className = "typing-dots";
  dots.setAttribute("aria-hidden", "true");
  for (let index = 0; index < 3; index += 1) {
    const dot = document.createElement("span");
    dot.className = "typing-dot";
    dots.appendChild(dot);
  }

  bubble.append(label, dots);
  body.append(meta, bubble);
  row.append(avatar, body);
  els.messages.appendChild(row);
  return row;
}

/* --------------------------------------------------------------------------
   Safe mini-markdown renderer
   -------------------------------------------------------------------------- */

const HTML_ESCAPES = {
  "&": "&amp;",
  "<": "&lt;",
  ">": "&gt;",
  '"': "&quot;",
  "'": "&#39;",
};

function escapeHtml(value) {
  return String(value).replace(/[&<>"']/g, (character) => HTML_ESCAPES[character]);
}

function formatInline(rawText) {
  let text = escapeHtml(rawText);
  const codeSpans = [];

  text = text.replace(/`([^`\n]+)`/g, (_match, code) => {
    const index = codeSpans.push(`<code>${code}</code>`) - 1;
    return `\u0000${index}\u0000`;
  });

  text = text.replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>");
  text = text.replace(/__([^_\n]+)__/g, "<strong>$1</strong>");
  text = text.replace(/(^|[^*])\*([^*\n]+)\*(?!\*)/g, "$1<em>$2</em>");

  text = text.replace(/\u0000(\d+)\u0000/g, (_match, index) => codeSpans[Number(index)] || "");
  return text;
}

function renderMarkdown(source) {
  const text = String(source || "").replace(/\r\n?/g, "\n");
  const codeBlocks = [];

  const withPlaceholders = text.replace(
    /```([A-Za-z0-9_+-]*)[ \t]*\n?([\s\S]*?)```/g,
    (_match, _language, code) => {
      const cleanCode = code.replace(/\n$/, "");
      codeBlocks.push(`<pre class="code-block"><code>${escapeHtml(cleanCode)}</code></pre>`);
      return `\n\n@@CODEBLOCK${codeBlocks.length - 1}@@\n\n`;
    }
  );

  const lines = withPlaceholders.split("\n");
  const html = [];
  let paragraph = [];
  let listType = null;

  const flushParagraph = () => {
    if (!paragraph.length) return;
    html.push(`<p>${paragraph.map(formatInline).join("<br>")}</p>`);
    paragraph = [];
  };

  const closeList = () => {
    if (!listType) return;
    html.push(listType === "ul" ? "</ul>" : "</ol>");
    listType = null;
  };

  const openList = (type) => {
    if (listType === type) return;
    closeList();
    html.push(type === "ul" ? "<ul>" : "<ol>");
    listType = type;
  };

  lines.forEach((rawLine) => {
    const line = rawLine.trim();

    if (!line) {
      flushParagraph();
      closeList();
      return;
    }

    const codeMatch = line.match(/^@@CODEBLOCK(\d+)@@$/);
    if (codeMatch) {
      flushParagraph();
      closeList();
      html.push(codeBlocks[Number(codeMatch[1])] || "");
      return;
    }

    const headingMatch = line.match(/^(#{1,4})\s+(.+)$/);
    if (headingMatch) {
      flushParagraph();
      closeList();
      const headingLevel = Math.min(4, headingMatch[1].length + 1);
      html.push(`<h${headingLevel}>${formatInline(headingMatch[2])}</h${headingLevel}>`);
      return;
    }

    const unorderedMatch = line.match(/^[-*+]\s+(.+)$/);
    if (unorderedMatch) {
      flushParagraph();
      openList("ul");
      html.push(`<li>${formatInline(unorderedMatch[1])}</li>`);
      return;
    }

    const orderedMatch = line.match(/^\d+[.)]\s+(.+)$/);
    if (orderedMatch) {
      flushParagraph();
      openList("ol");
      html.push(`<li>${formatInline(orderedMatch[1])}</li>`);
      return;
    }

    closeList();
    paragraph.push(line);
  });

  flushParagraph();
  closeList();
  return html.join("\n");
}

/* --------------------------------------------------------------------------
   Start
   -------------------------------------------------------------------------- */

async function init() {
  cacheElements();
  bindEvents();
  setMode("login");

  if (!state.token) {
    showAuth();
    return;
  }

  try {
    const user = await api("/api/auth/me");
    state.user = user;
    showApp();
  } catch (error) {
    if (error.status === 401) return;
    clearSession();
    showAuth();
    setMode("login");
    showAuthError(error.message);
  }
}

init();
