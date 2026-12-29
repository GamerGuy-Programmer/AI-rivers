"use strict";

// All model and user text is inserted with textContent, never as HTML.
const $ = (id) => document.getElementById(id);

const fromUrl = new URLSearchParams(location.hash.slice(1)).get("token");
if (fromUrl) {
  sessionStorage.setItem("token", fromUrl);
  history.replaceState(null, "", "/");
}
const token = sessionStorage.getItem("token") || "";

let accounts = [];
let chats = [];
let chatId = null;
let running = null; // AbortController while a reply is streaming
const modelCache = {};

async function api(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: { "X-AIRivers-Token": token, "Content-Type": "application/json" },
  });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(body.error || `Request failed (${response.status})`);
  }
  return response;
}
const getJson = async (path, options) => (await api(path, options)).json();

function showError(message) {
  $("error").textContent = message;
  $("error").hidden = !message;
}

// The reply's own buttons. Only the newest reply can be regenerated.
function addActions(message, text) {
  const actions = element("div", "actions");
  actions.append(copyButton(text));
  message.append(actions);
}

function offerRegenerate() {
  document.querySelector(".regenerate")?.remove();
  const last = $("messages").lastElementChild;
  if (!chatId || !last?.classList.contains("assistant")) return;
  const button = element("button", "regenerate", "Regenerate");
  button.type = "button";
  button.onclick = () => stream({ regenerate: true });
  last.querySelector(".actions").append(button);
}

function addMessage(role, text, model) {
  document.querySelector(".empty")?.remove();
  const message = element("article", `message ${role}`);
  const body = element("div", "body");
  message.append(element("div", "who", role === "user" ? "You" : model || "Assistant"), body);
  if (role === "user") body.append(element("div", "text", text));
  else renderMarkdown(body, text);
  $("messages").append(message);
  return { message, body };
}

function showEmpty() {
  const text = accounts.length
    ? "Pick an account and a model, then type a message."
    : "Connect an account to start chatting.";
  $("messages").replaceChildren(element("p", "empty", text));
}

function renderChats() {
  $("chats").replaceChildren(...chats.map((chat) => {
    const row = element("div", chat.id === chatId ? "chat-row active" : "chat-row");
    const open = element("button", "open", chat.title);
    open.onclick = () => openChat(chat.id);
    const rename = element("button", "rename", "✎");
    rename.setAttribute("aria-label", `Rename chat: ${chat.title}`);
    rename.onclick = async () => {
      const title = prompt("Chat name", chat.title);
      if (!title?.trim()) return;
      try {
        await api(`/api/chats/${chat.id}`, { method: "PATCH", body: JSON.stringify({ title }) });
        await refresh();
      } catch (error) {
        showError(error.message);
      }
    };
    const remove = element("button", "delete", "×");
    remove.setAttribute("aria-label", `Delete chat: ${chat.title}`);
    remove.onclick = async () => {
      if (running || !confirm(`Delete "${chat.title}"?`)) return;
      await api(`/api/chats/${chat.id}`, { method: "DELETE" });
      if (chat.id === chatId) newChat();
      await refresh();
    };
    row.append(open, rename, remove);
    return row;
  }));
  if (!chats.length && $("search").value) $("chats").append(element("p", "none", "No chats match."));
}

async function loadChats() {
  const query = $("search").value;
  const found = await getJson(`/api/chats?q=${encodeURIComponent(query)}`);
  if (query !== $("search").value) return; // a newer search is on its way
  chats = found.chats;
  renderChats();
}

async function openChat(id) {
  if (running) return;
  try {
    const chat = await getJson(`/api/chats/${id}`);
    chatId = id;
    showError("");
    $("messages").replaceChildren();
    for (const item of chat.messages) {
      const { message } = addMessage(item.role, item.content, item.model);
      if (item.role === "assistant") addActions(message, item.content);
    }
    offerRegenerate();
    if (accounts.some((account) => account.account_id === chat.account_id)) {
      $("account").value = chat.account_id;
      await loadModels(chat.model);
    }
    renderChats();
    document.body.classList.remove("show-sidebar");
    $("messages").scrollTop = $("messages").scrollHeight;
  } catch (error) {
    showError(error.message);
  }
}

function newChat() {
  if (running) return;
  chatId = null;
  showError("");
  showEmpty();
  renderChats();
  document.body.classList.remove("show-sidebar");
  $("input").focus();
}

async function loadModels(preferred) {
  const id = $("account").value;
  $("model").replaceChildren();
  if (!id) return;
  try {
    modelCache[id] ||= (await getJson(`/api/accounts/${id}/models`)).models;
  } catch (error) {
    showError(error.message);
    return;
  }
  if (id !== $("account").value) return; // the user switched while this was loading
  const account = accounts.find((item) => item.account_id === id);
  const wanted = preferred || localStorage.getItem(`model.${id}`) || account.model;
  const models = [...modelCache[id]];
  if (wanted && wanted !== "default" && !models.includes(wanted)) models.unshift(wanted);
  $("model").replaceChildren(...models.map(
    (name) => new Option(name === "plan-default" ? "Plan default" : name, name)));
  if (models.includes(wanted)) $("model").value = wanted;
}

function accountName(account) {
  return account.auth_type === "subscription" ? account.label : `${account.label} (${account.provider} key)`;
}

function renderAccounts() {
  const selected = $("account").value;
  $("account").replaceChildren(...accounts.map(
    (account) => new Option(accountName(account), account.account_id)));
  if (accounts.some((account) => account.account_id === selected)) $("account").value = selected;
  $("account-list").replaceChildren(...accounts.map((account) => {
    const item = element("li", "", accountName(account));
    const remove = element("button", "", "Remove");
    remove.onclick = async () => {
      const question = account.auth_type === "subscription"
        ? `Remove "${account.label}" from the hub? You stay signed in to the provider's program.`
        : `Remove "${account.label}" and delete its stored key?`;
      if (!confirm(question)) return;
      await api(`/api/accounts/${account.account_id}`, { method: "DELETE" });
      delete modelCache[account.account_id];
      await refresh();
      await loadModels();
    };
    item.append(remove);
    return item;
  }));
  $("send").disabled = !accounts.length;
}

async function refresh() {
  const state = await getJson("/api/state");
  accounts = state.accounts;
  renderAccounts();
  await loadChats();
}

function send(event) {
  event.preventDefault();
  if ($("input").value.trim()) stream({ message: $("input").value });
}

// Streams one reply, either to a new message or again for the last one.
async function stream({ message: text = "", regenerate = false }) {
  const model = $("model").value;
  const account = $("account").value;
  if (running) return;
  if (!account || !model) return showError("Pick an account and a model first.");
  showError("");
  running = new AbortController();
  $("send").hidden = true;
  $("stop").hidden = false;
  localStorage.setItem(`model.${account}`, model);
  document.querySelector(".regenerate")?.remove();
  let question = null;
  let previous = null; // the reply being regenerated, kept until the new one finishes
  if (regenerate) {
    previous = $("messages").lastElementChild;
    previous.hidden = true;
  } else {
    $("input").value = "";
    question = addMessage("user", text);
  }
  const answer = addMessage("assistant", "…", model);
  let reply = "";
  let failure = "";
  let finished = false;
  const previousChat = chatId;
  try {
    const response = await api("/api/chat", {
      method: "POST",
      signal: running.signal,
      body: JSON.stringify({ chat_id: chatId, account_id: account, model, message: text, regenerate }),
    });
    const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
    let buffer = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      const lines = (buffer + value).split("\n");
      buffer = lines.pop();
      for (const line of lines) {
        const data = JSON.parse(line);
        if (data.chat_id) chatId = data.chat_id;
        if (data.error) failure = data.error;
        if (data.done) finished = true;
        if (data.delta) {
          const box = $("messages");
          const atBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 80;
          reply += data.delta;
          renderMarkdown(answer.body, reply);
          if (atBottom) box.scrollTop = box.scrollHeight;
        }
      }
    }
    if (!finished && !failure) failure = "The connection closed before the reply finished.";
  } catch (error) {
    if (error.name !== "AbortError") failure = error.message;
  }
  if (regenerate && !finished) {
    answer.message.remove();
    previous.hidden = false;
  } else if (!reply) {
    // Nothing was saved, so put the message back for another try.
    question?.message.remove();
    answer.message.remove();
    chatId = previousChat;
    $("input").value = text;
    if (!$("messages").children.length) showEmpty();
  } else {
    previous?.remove();
    addActions(answer.message, reply);
  }
  running = null;
  $("send").hidden = false;
  $("stop").hidden = true;
  showError(failure);
  // After Stop the server saves the partial reply a moment later.
  await new Promise((resolve) => setTimeout(resolve, 300));
  await refresh().catch((error) => showError(error.message));
  if (!running) offerRegenerate();
}

$("search").oninput = () => loadChats().catch((error) => showError(error.message));
$("composer").onsubmit = send;
$("input").onkeydown = (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    $("composer").requestSubmit();
  }
};
$("stop").onclick = () => running?.abort();
$("new-chat").onclick = newChat;
$("menu").onclick = () => document.body.classList.toggle("show-sidebar");
$("account").onchange = () => loadModels();
$("open-accounts").onclick = () => $("accounts-dialog").showModal();
$("close-accounts").onclick = () => $("accounts-dialog").close();
function planStatus(text, install = "") {
  $("plan-status").textContent = text;
  $("plan-status").hidden = !text;
  $("plan-install").textContent = install;
  $("plan-install").hidden = !install;
}

async function connectPlan(provider) {
  const buttons = document.querySelectorAll("[data-plan]");
  buttons.forEach((button) => { button.disabled = true; });
  planStatus("Checking…");
  try {
    let result = await getJson(`/api/plans/${provider}`, { method: "POST" });
    // The sign-in happens in another window, so check back until it is done.
    const deadline = Date.now() + 5 * 60 * 1000;
    while (result.status === "waiting" && Date.now() < deadline && $("accounts-dialog").open) {
      planStatus(`Finish signing in to ${result.name} in the window that opened.`);
      await new Promise((resolve) => setTimeout(resolve, 3000));
      result = await getJson(`/api/plans/${provider}`);
    }
    if (result.status === "missing") {
      planStatus(`${result.name} is not installed. Run this in PowerShell, then press the button again:`, result.install);
    } else if (result.status === "waiting") {
      planStatus("Sign-in was not finished. Press the button to try again.");
    } else {
      planStatus("");
      await refresh();
      $("account").value = result.account.account_id;
      await loadModels();
      if (!chatId) showEmpty();
      $("accounts-dialog").close();
    }
  } catch (error) {
    planStatus(error.message);
  }
  buttons.forEach((button) => { button.disabled = false; });
}
document.querySelectorAll("[data-plan]").forEach((button) => {
  button.onclick = () => connectPlan(button.dataset.plan);
});
$("account-form").onsubmit = async (event) => {
  event.preventDefault();
  const form = event.target;
  const button = form.querySelector(".primary");
  button.disabled = true;
  $("account-error").hidden = true;
  try {
    const added = await getJson("/api/accounts", {
      method: "POST",
      body: JSON.stringify(Object.fromEntries(new FormData(form))),
    });
    form.reset();
    modelCache[added.account.account_id] = added.models;
    await refresh();
    $("account").value = added.account.account_id;
    await loadModels();
    if (!chatId) showEmpty();
    $("accounts-dialog").close();
  } catch (error) {
    $("account-error").textContent = error.message;
    $("account-error").hidden = false;
  }
  button.disabled = false;
};

(async () => {
  try {
    await refresh();
    showEmpty();
    await loadModels();
    if (!accounts.length) $("accounts-dialog").showModal();
  } catch (error) {
    showError(error.message);
  }
})();
