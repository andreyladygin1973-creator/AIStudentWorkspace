/* Рабочее место ученика — чат */
(function (global) {
  "use strict";
  const A = global.AIWS;
  const S = A.state;
  const chat = S.chat;

  let streamRenderTimer = null;
  let sendCounter = 0;

  const SUGGESTIONS = [
    { icon: "book", title: "Объясни простыми словами", sub: "например, что такое рекурсия", prompt: "Объясни простыми словами, что такое рекурсия, и приведи понятный пример." },
    { icon: "terminal", title: "Напиши код на Python", sub: "чтение чисел из файла", prompt: "Напиши на Python функцию, которая читает числа из файла и считает их сумму. Поясни код." },
    { icon: "alert-triangle", title: "Помоги найти ошибку", sub: "чек-лист отладки", prompt: "Помоги найти ошибку в коде: с чего начать отладку и какие данные нужны?" },
    { icon: "folder", title: "Как работать с проектами", sub: "файлы, редактор, изображения", prompt: "Расскажи, как работать с проектами, файлами и изображениями в этом рабочем месте." },
  ];

  function isCurrent(seq) {
    return S.routeSeq === seq && S.route.name === "chat";
  }

  function models() {
    return ((S.status && S.status.models) || []).filter((m) => m && m.id);
  }

  function modelInfo(id) {
    return models().find((m) => m.id === id) || { id: id || "", label: id || "Модель", hint: "", api: "chat", api_label: "API" };
  }

  function defaultModel() {
    const list = models();
    if (!list.length) return "";
    if (chat.draftModel && list.some((m) => m.id === chat.draftModel)) return chat.draftModel;
    const st = S.status || {};
    if (st.default_model && list.some((m) => m.id === st.default_model)) return st.default_model;
    return list[0].id;
  }

  function findMessage(id) {
    return chat.messages.find((m) => String(m.id) === String(id));
  }

  function previewText(text) {
    return String(text || "").replace(/\s+/g, " ").trim().slice(0, 140);
  }

  function upsertConversation(conv, extra = {}) {
    if (!conv || !conv.id) return;
    const idx = S.conversations.findIndex((c) => c.id === conv.id);
    const base = idx >= 0 ? Object.assign({}, S.conversations[idx]) : { message_count: 0, preview: "" };
    const merged = Object.assign({}, base, conv, extra);
    if (idx >= 0) S.conversations.splice(idx, 1);
    S.conversations.unshift(merged);
    if (chat.conversation && chat.conversation.id === merged.id) chat.conversation = Object.assign({}, chat.conversation, conv);
  }

  async function refreshConversationsList() {
    try {
      const res = await A.api("/api/conversations");
      S.conversations = res.conversations || [];
      if (S.route.name === "chat") {
        renderConversationList();
        if (chat.activeId) {
          const fresh = S.conversations.find((c) => c.id === chat.activeId);
          if (fresh) {
            chat.conversation = Object.assign({}, chat.conversation || {}, fresh);
            updateHeader();
          }
        }
      }
    } catch (_e) { /* не критично */ }
  }

  // -----------------------------------------------------------------------
  // Разметка сообщений
  // -----------------------------------------------------------------------
  function typingHtml() {
    return '<div class="typing" aria-label="Ассистент печатает"><span></span><span></span><span></span></div>';
  }

  function messageBodyHtml(msg, streaming) {
    let html = "";
    if (msg.reasoning) {
      const isThinking = streaming && !msg.content;
      const open = msg._reasoningOpen === true || isThinking;
      html += `<details class="reasoning${isThinking ? " is-streaming" : ""}"${open ? " open" : ""}>
        <summary>${A.icon("chevron-right")}${A.icon("sparkles", "reasoning-spark")}<span class="reasoning-label">${isThinking ? "Модель размышляет" : "Размышления модели"}</span></summary>
        <div class="reasoning-body">${A.esc(msg.reasoning)}</div>
      </details>`;
    }
    if (msg.content) {
      html += `<div class="md">${A.renderMarkdown(msg.content)}${streaming ? '<span class="stream-cursor" aria-hidden="true"></span>' : ""}</div>`;
    } else if (streaming) {
      html += typingHtml();
    }
    if (!html) html = streaming ? typingHtml() : '<div class="md"><p class="muted">Пустой ответ</p></div>';
    return html;
  }

  function messageMetaHtml(msg, streaming) {
    if (msg.role === "user") {
      return `<span>${A.esc(A.formatClock(msg.created_at))}</span><span class="meta-sep"></span>
        <button type="button" class="msg-copy" data-action="copy-msg" data-msg-id="${A.escAttr(msg.id)}" title="Скопировать сообщение">${A.icon("copy")}<span>Копировать</span></button>`;
    }
    if (streaming && msg.status === "streaming") {
      return `<span class="msg-status streaming">${A.icon("sparkles", "icon-sm")}Генерирует ответ…</span>`;
    }
    const parts = [];
    if (msg.model) parts.push(`<span class="mono">${A.esc(msg.model)}</span>`);
    const hasTokens = Number(msg.input_tokens || 0) > 0 || Number(msg.output_tokens || 0) > 0;
    if (hasTokens) {
      parts.push(`<span title="Токены запроса и ответа">${A.fmtNum(msg.input_tokens || 0)} → ${A.fmtNum(msg.output_tokens || 0)} ток.</span>`);
    }
    if (msg.cost_usd !== null && msg.cost_usd !== undefined) {
      parts.push(`<span title="Оценка стоимости запроса">≈ ${A.fmtUsd(msg.cost_usd)}</span>`);
    }
    if (msg.status === "stopped") parts.push('<span class="msg-status stopped">остановлено</span>');
    if (msg.status === "error") parts.push('<span class="msg-status error">прервано</span>');
    if (msg.created_at) parts.push(`<span>${A.esc(A.formatClock(msg.created_at))}</span>`);
    const sep = '<span class="meta-sep"></span>';
    const meta = parts.join(sep);
    const copy = msg.content
      ? `<button type="button" class="msg-copy" data-action="copy-msg" data-msg-id="${A.escAttr(msg.id)}" title="Скопировать ответ">${A.icon("copy")}<span>Копировать</span></button>`
      : "";
    return (meta ? meta + sep : "") + copy;
  }

  function messageHtml(msg, streaming) {
    const isUser = msg.role === "user";
    const avatar = isUser ? A.icon("edit") : A.icon("sparkles");
    const cls = `msg ${isUser ? "user" : "assistant"}${streaming ? " streaming" : ""}`;
    return `<div class="${cls}" data-msg-id="${A.escAttr(msg.id)}">
      <div class="msg-avatar" aria-hidden="true">${avatar}</div>
      <div class="msg-body">
        <div class="msg-bubble">${messageBodyHtml(msg, streaming)}</div>
        <div class="msg-meta">${messageMetaHtml(msg, streaming)}</div>
      </div>
    </div>`;
  }

  function chatErrorHtml(err) {
    const message = A.esc(err.message || "Не удалось получить ответ.");
    return `<div class="chat-error" role="alert">
      ${A.icon("alert-circle")}
      <div class="grow">
        <div class="chat-error-title">Не удалось получить ответ</div>
        <div>${message}</div>
        <div class="chat-error-actions">
          <button type="button" class="btn btn-secondary btn-sm" data-action="open-settings">${A.icon("settings")}Открыть настройки</button>
        </div>
      </div>
    </div>`;
  }

  function emptyChatHtml() {
    const demo = S.status && S.status.demo;
    const configured = S.status && S.status.configured;
    const subtitle = demo
      ? "Сейчас включён демо-режим: ответы формируются локально, без обращения к Vopros API. Задайте вопрос по учёбе или попросите помочь с кодом."
      : configured
        ? "Задайте вопрос по учёбе, попросите объяснить тему или помочь с кодом. Ответ появится здесь."
        : "Чат ещё не подключён. Укажите API-ключ в настройках или включите демо-режим.";
    const cards = SUGGESTIONS.map((s) => `<button type="button" class="suggestion" data-prompt="${A.escAttr(s.prompt)}">
      <span class="suggestion-icon">${A.icon(s.icon)}</span>
      <span class="grow"><span class="suggestion-title" style="display:block">${A.esc(s.title)}</span><span class="suggestion-sub" style="display:block">${A.esc(s.sub)}</span></span>
    </button>`).join("");
    return `<div class="chat-empty">
      <div class="chat-empty-orb" aria-hidden="true">${A.icon("sparkles")}</div>
      <h2>Чем помочь сегодня?</h2>
      <p>${A.esc(subtitle)}</p>
      <div class="suggestions">${cards}</div>
    </div>`;
  }

  function renderMessages(forceScroll = false) {
    const el = document.getElementById("messages");
    if (!el) return;
    if (chat.loading) {
      el.innerHTML = '<div class="chat-loading"><span class="spinner"></span>Загружаем диалог…</div>';
      return;
    }
    if (!chat.messages.length && !chat.error) {
      el.innerHTML = emptyChatHtml();
      return;
    }
    let html = "";
    for (const msg of chat.messages) {
      html += messageHtml(msg, !!(chat.streaming && String(msg.id) === String(chat.streaming.assistantId)));
    }
    if (chat.error) html += chatErrorHtml(chat.error);
    el.innerHTML = html;
    if (forceScroll) {
      requestAnimationFrame(() => { el.scrollTop = el.scrollHeight; });
    }
  }

  function isNearBottom(el) {
    return el.scrollHeight - el.scrollTop - el.clientHeight < 150;
  }

  function scrollToBottom(force = false) {
    const el = document.getElementById("messages");
    if (!el) return;
    if (force || isNearBottom(el)) el.scrollTop = el.scrollHeight;
  }

  function clearStreamTimer() {
    if (streamRenderTimer) {
      clearTimeout(streamRenderTimer);
      streamRenderTimer = null;
    }
  }

  function updateStreamingDom(msg) {
    const el = document.getElementById("messages");
    if (!el) return;
    const node = el.querySelector(`.msg[data-msg-id="${CSS.escape(String(msg.id))}"]`);
    if (!node) return;
    const bubble = node.querySelector(".msg-bubble");
    if (!bubble) return;
    const stick = isNearBottom(el);
    bubble.innerHTML = messageBodyHtml(msg, true);
    if (msg.reasoning && !msg.content) {
      const rb = node.querySelector(".reasoning[open] .reasoning-body");
      if (rb) rb.scrollTop = rb.scrollHeight;
    }
    if (stick) el.scrollTop = el.scrollHeight;
  }

  function scheduleStreamRender(msg) {
    if (streamRenderTimer) return;
    streamRenderTimer = setTimeout(() => {
      streamRenderTimer = null;
      const st = chat.streaming;
      if (!st) return;
      const m = findMessage(st.assistantId);
      if (m) updateStreamingDom(m);
    }, 36);
  }

  // -----------------------------------------------------------------------
  // Заголовок, список диалогов, выбор модели
  // -----------------------------------------------------------------------
  function updateHeader() {
    const titleEl = document.getElementById("chat-title");
    const renameBtn = document.getElementById("rename-conv-btn");
    if (titleEl) titleEl.textContent = chat.conversation ? chat.conversation.title : "Новый чат";
    if (renameBtn) {
      renameBtn.style.display = chat.conversation ? "" : "none";
      renameBtn.disabled = !!chat.streaming;
    }
  }

  function updateKindBadge() {
    const wrap = document.getElementById("chat-kind-badge");
    if (!wrap) return;
    const m = modelInfo(defaultModel());
    wrap.innerHTML = A.kindBadge(m.api);
  }

  function renderModelSelect() {
    const sel = document.getElementById("chat-model");
    if (!sel) return;
    const list = models();
    const current = defaultModel();
    sel.innerHTML = list.length
      ? list.map((m) => `<option value="${A.escAttr(m.id)}"${m.id === current ? " selected" : ""}>${A.esc(m.label)}${m.label !== m.id ? " — " + A.esc(m.id) : ""}</option>`).join("")
      : '<option value="">Нет доступных моделей</option>';
    sel.disabled = !!chat.streaming || !(S.status && S.status.configured) || !list.length;
    updateKindBadge();
    updateComposerHint();
  }

  function conversationItemHtml(conv) {
    const active = chat.activeId && conv.id === chat.activeId;
    const count = conv.message_count ? `${conv.message_count} ${A.plural(conv.message_count, "сообщение", "сообщения", "сообщений")}` : "";
    const time = A.formatListTime(conv.updated_at || conv.created_at);
    const preview = conv.preview || "Нет сообщений";
    return `<div class="conv-item${active ? " active" : ""}" role="button" tabindex="0" data-conv-id="${A.escAttr(conv.id)}" aria-current="${active ? "true" : "false"}">
      <span class="conv-title">${A.esc(conv.title || "Новый чат")}</span>
      <span class="conv-preview">${A.esc(preview)}</span>
      <span class="conv-meta"><span>${A.esc(time)}</span>${count ? `<span>·</span><span>${A.esc(count)}</span>` : ""}</span>
      <button type="button" class="conv-delete" data-action="delete-conv" data-conv-id="${A.escAttr(conv.id)}" title="Удалить диалог" aria-label="Удалить диалог">${A.icon("trash")}</button>
    </div>`;
  }

  function renderConversationList() {
    const wrap = document.getElementById("conv-list");
    if (!wrap) return;
    const filter = (chat.listFilter || "").trim().toLowerCase();
    const list = S.conversations.filter((c) => {
      if (!filter) return true;
      return String(c.title || "").toLowerCase().includes(filter) || String(c.preview || "").toLowerCase().includes(filter);
    });
    if (!S.conversations.length) {
      wrap.innerHTML = '<div class="conv-empty">Пока нет диалогов.<br>Начните первый — он появится здесь.</div>';
      return;
    }
    if (!list.length) {
      wrap.innerHTML = '<div class="conv-empty">Ничего не найдено.<br>Попробуйте изменить запрос.</div>';
      return;
    }
    wrap.innerHTML = list.map(conversationItemHtml).join("");
  }

  // -----------------------------------------------------------------------
  // Композер
  // -----------------------------------------------------------------------
  function autoResize(ta) {
    if (!ta) return;
    ta.style.height = "auto";
    ta.style.height = Math.min(ta.scrollHeight, 190) + "px";
  }

  function composerHintText() {
    const info = modelInfo(defaultModel());
    if (S.status && S.status.demo) return "Демо-режим · ответы локальные";
    if (!info.id) return "";
    return `${info.label} · ${info.api_label}`;
  }

  function updateComposerHint() {
    const right = document.getElementById("composer-hint-right");
    if (right) right.textContent = composerHintText();
  }

  function updateSendButton() {
    const ta = document.getElementById("composer-input");
    const btn = document.getElementById("composer-send");
    if (!btn || !ta) return;
    const streaming = !!chat.streaming;
    btn.classList.toggle("streaming", streaming);
    btn.innerHTML = streaming ? A.icon("stop") : A.icon("send");
    btn.title = streaming ? "Остановить генерацию" : "Отправить сообщение";
    btn.setAttribute("aria-label", streaming ? "Остановить генерацию" : "Отправить сообщение");
    btn.disabled = !streaming && !ta.value.trim();
    const demo = S.status && S.status.demo;
    if (streaming) ta.placeholder = "Ассистент отвечает… Нажмите ■, чтобы остановить";
    else ta.placeholder = demo ? "Демо-режим: спросите что-нибудь…" : "Спросите что-нибудь или опишите задачу…";
  }

  function setComposerStreaming() {
    const sel = document.getElementById("chat-model");
    if (sel) sel.disabled = !!chat.streaming || !(S.status && S.status.configured) || !models().length;
    const renameBtn = document.getElementById("rename-conv-btn");
    if (renameBtn) renameBtn.disabled = !!chat.streaming;
    updateSendButton();
    updateComposerHint();
  }

  function renderComposer() {
    const wrap = document.getElementById("composer-wrap");
    if (!wrap) return;
    const configured = S.status && S.status.configured;
    if (!configured) {
      wrap.innerHTML = `<div class="chat-setup">
        <div class="chat-setup-main">${A.icon("alert-triangle")}
          <div><strong>Чат пока не подключён.</strong> Укажите API-ключ Vopros API в настройках или включите демо-режим, чтобы попробовать интерфейс без шлюза.</div>
        </div>
        <div class="form-actions">
          <button type="button" class="btn btn-primary btn-sm" data-action="open-settings">${A.icon("key")}Настроить</button>
          <button type="button" class="btn btn-secondary btn-sm" data-action="chat-demo">${A.icon("sparkles")}Включить демо-режим</button>
        </div>
      </div>`;
      return;
    }
    wrap.innerHTML = `<div class="composer">
        <textarea id="composer-input" rows="1" placeholder="Спросите что-нибудь или опишите задачу…" aria-label="Сообщение"></textarea>
        <button type="button" class="composer-send" id="composer-send" aria-label="Отправить сообщение" title="Отправить сообщение">${A.icon("send")}</button>
      </div>
      <div class="composer-hint">
        <span><kbd>Enter</kbd> — отправить <span class="hint-extra">· <kbd>Shift</kbd>+<kbd>Enter</kbd> — новая строка</span></span>
        <span id="composer-hint-right"></span>
      </div>`;
    const ta = document.getElementById("composer-input");
    const btn = document.getElementById("composer-send");
    ta.addEventListener("input", () => { autoResize(ta); updateSendButton(); });
    ta.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
        e.preventDefault();
        if (!chat.streaming) sendMessage(ta.value);
      }
    });
    btn.addEventListener("click", () => {
      if (chat.streaming) stopStreaming();
      else sendMessage(ta.value);
    });
    autoResize(ta);
    updateSendButton();
    updateComposerHint();
  }

  function clearComposer() {
    const ta = document.getElementById("composer-input");
    if (ta) {
      ta.value = "";
      autoResize(ta);
    }
    updateSendButton();
  }

  // -----------------------------------------------------------------------
  // Отправка сообщения и приём SSE
  // -----------------------------------------------------------------------
  function stopStreaming() {
    if (chat.streaming && chat.streaming.controller) {
      chat.streaming.controller.abort();
    }
  }

  async function sendMessage(rawText) {
    const text = String(rawText || "").trim();
    if (!text || chat.streaming) return;
    if (!(S.status && S.status.configured)) {
      A.toast("Сначала укажите API-ключ в настройках или включите демо-режим.", "warning");
      return;
    }
    const list = models();
    let model = defaultModel();
    if (!model || !list.some((m) => m.id === model)) {
      A.toast("В настройках не выбрана доступная модель.", "error");
      return;
    }
    chat.draftModel = model;
    chat.error = null;

    const nonce = ++sendCounter;
    const tempUserId = `tmp-u-${Date.now()}-${nonce}`;
    const tempAId = `tmp-a-${Date.now()}-${nonce}`;
    const convIdBefore = chat.activeId;
    const userMsg = { id: tempUserId, role: "user", content: text, model, created_at: new Date().toISOString() };
    const assistantMsg = {
      id: tempAId, role: "assistant", content: "", reasoning: "", model, status: "streaming",
      created_at: new Date().toISOString(), input_tokens: 0, output_tokens: 0,
    };
    chat.messages.push(userMsg, assistantMsg);
    renderMessages(true);
    clearComposer();

    const controller = new AbortController();
    const streamInfo = { controller, assistantId: tempAId, conversationId: convIdBefore, model };
    chat.streaming = streamInfo;
    setComposerStreaming();

    let gotDone = false;
    let gotError = false;
    let metaReceived = false;

    try {
      const resp = await fetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-AIWS-Token": A.token },
        body: JSON.stringify({ message: text, model, conversation_id: convIdBefore || undefined }),
        signal: controller.signal,
      });
      if (!resp.ok) {
        let msg = `Ошибка запроса (${resp.status})`;
        let code = "error";
        try {
          const data = await resp.json();
          if (data && data.error) { msg = data.error.message || msg; code = data.error.code || code; }
        } catch (_e) { /* ignore */ }
        throw new A.ApiError(msg, resp.status, code);
      }
      if (!resp.body) throw new Error("Поток ответа не поддерживается этим браузером.");

      const reader = resp.body.getReader();
      const decoder = new TextDecoder("utf-8");
      let buffer = "";

      const handleEvent = (obj) => {
        if (!obj || typeof obj !== "object") return;
        switch (obj.type) {
          case "meta":
            if (obj.conversation) {
              const metaConv = obj.conversation;
              metaReceived = true;
              if (!chat.activeId) {
                chat.activeId = metaConv.id;
                chat.conversation = metaConv;
                S.route.params = [metaConv.id];
                const newHash = "#/chat/" + encodeURIComponent(metaConv.id);
                if (location.hash !== newHash) history.replaceState(null, "", newHash);
              } else {
                chat.conversation = Object.assign({}, chat.conversation || {}, metaConv);
              }
              upsertConversation(metaConv);
              renderConversationList();
              updateHeader();
            }
            break;
          case "reasoning":
            assistantMsg.reasoning += obj.text || "";
            scheduleStreamRender(assistantMsg);
            break;
          case "delta":
            assistantMsg.content += obj.text || "";
            scheduleStreamRender(assistantMsg);
            break;
          case "error":
            gotError = true;
            chat.error = { message: obj.message || "Не удалось получить ответ.", code: "provider_error" };
            if (obj.message_saved) {
              Object.assign(assistantMsg, obj.message_saved);
            }
            assistantMsg.status = (obj.message_saved && obj.message_saved.status) || "error";
            if (obj.usage) {
              assistantMsg.input_tokens = obj.usage.input_tokens || assistantMsg.input_tokens;
              assistantMsg.output_tokens = obj.usage.output_tokens || assistantMsg.output_tokens;
            }
            if (obj.cost_usd !== undefined) assistantMsg.cost_usd = obj.cost_usd;
            if (obj.conversation) {
              chat.conversation = Object.assign({}, chat.conversation || {}, obj.conversation);
              upsertConversation(obj.conversation);
              renderConversationList();
              updateHeader();
            }
            scheduleStreamRender(assistantMsg);
            break;
          case "done":
            gotDone = true;
            if (obj.message) {
              Object.assign(assistantMsg, obj.message);
            } else {
              assistantMsg.status = "done";
            }
            assistantMsg.cost_usd = obj.cost_usd;
            assistantMsg.balance_usd = obj.balance_usd;
            if (obj.conversation) {
              chat.conversation = Object.assign({}, chat.conversation || {}, obj.conversation);
              upsertConversation(obj.conversation, { preview: previewText(assistantMsg.content || assistantMsg.reasoning) });
              renderConversationList();
              updateHeader();
            }
            break;
          default:
            break;
        }
      };

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        let match;
        while ((match = buffer.match(/\r?\n\r?\n/)) && match.index !== undefined) {
          const rawEvent = buffer.slice(0, match.index);
          buffer = buffer.slice(match.index + match[0].length);
          const dataLines = rawEvent.split(/\r?\n/).filter((l) => l.startsWith("data:")).map((l) => l.slice(5).replace(/^ /, ""));
          if (!dataLines.length) continue;
          const dataStr = dataLines.join("\n").trim();
          if (!dataStr || dataStr === "[DONE]") continue;
          let obj = null;
          try { obj = JSON.parse(dataStr); } catch (_e) { continue; }
          handleEvent(obj);
        }
      }
      buffer += decoder.decode();
      if (buffer.trim()) {
        const dataLines = buffer.split(/\r?\n/).filter((l) => l.startsWith("data:")).map((l) => l.slice(5).replace(/^ /, ""));
        if (dataLines.length) {
          try { handleEvent(JSON.parse(dataLines.join("\n"))); } catch (_e) { /* ignore */ }
        }
      }
      if (!gotDone && !gotError) {
        throw new Error("Соединение с сервером неожиданно завершилось. Попробуйте отправить сообщение ещё раз.");
      }
    } catch (err) {
      if (err && err.name === "AbortError") {
        if (assistantMsg.status === "streaming") assistantMsg.status = "stopped";
      } else if (err instanceof A.ApiError && err.code === "unauthorized") {
        chat.error = { message: err.message, code: err.code };
        assistantMsg.status = "error";
      } else {
        chat.error = { message: A.errorMessage(err), code: (err && err.code) || "error" };
        assistantMsg.status = "error";
      }
    } finally {
      clearStreamTimer();
      const stillOwner = chat.streaming === streamInfo;
      if (assistantMsg.status === "streaming") assistantMsg.status = "stopped";
      if (stillOwner) {
        chat.streaming = null;
        // Если ответа нет и он не сохранён — убираем пустой пузырь, ошибка показывается карточкой.
        if (assistantMsg.status === "error" && !assistantMsg.content && !assistantMsg.reasoning) {
          chat.messages = chat.messages.filter((m) => m !== assistantMsg);
        }
        if (assistantMsg.status === "stopped" && !assistantMsg.content && !assistantMsg.reasoning) {
          chat.messages = chat.messages.filter((m) => m !== assistantMsg);
        }
        setComposerStreaming();
        renderMessages(false);
        scrollToBottom(false);
        const ta = document.getElementById("composer-input");
        if (ta && S.route.name === "chat") ta.focus({ preventScroll: true });
        if (metaReceived || gotDone || gotError) {
          refreshConversationsList();
        } else if (convIdBefore) {
          refreshConversationsList();
        }
      } else if (assistantMsg.status === "error" && !assistantMsg.content && !assistantMsg.reasoning) {
        chat.messages = chat.messages.filter((m) => m !== assistantMsg);
      }
    }
  }

  // -----------------------------------------------------------------------
  // Действия с диалогами
  // -----------------------------------------------------------------------
  async function renameConversation() {
    if (!chat.conversation || chat.streaming) return;
    const conv = chat.conversation;
    const value = await A.promptModal({
      title: "Переименовать диалог",
      label: "Название диалога",
      value: conv.title || "",
      placeholder: "Например: Подготовка к зачёту",
      hint: "До 120 символов.",
      icon: "edit",
      confirmText: "Сохранить",
      validate: (raw) => {
        const v = raw.trim();
        if (!v) return "Введите название диалога.";
        if (v.length > 120) return "Название слишком длинное (максимум 120 символов).";
        return "";
      },
    });
    if (value === null) return;
    try {
      const res = await A.api(`/api/conversations/${encodeURIComponent(conv.id)}`, { method: "PATCH", body: { title: value } });
      chat.conversation = Object.assign({}, chat.conversation, res.conversation);
      upsertConversation(res.conversation);
      updateHeader();
      renderConversationList();
      A.toast("Диалог переименован.", "success", 2600);
    } catch (err) {
      A.toast(A.errorMessage(err), "error");
    }
  }

  async function deleteConversation(id) {
    const conv = S.conversations.find((c) => c.id === id) || (chat.conversation && chat.conversation.id === id ? chat.conversation : null);
    const title = conv ? conv.title : "этот диалог";
    const ok = await A.confirmModal({
      title: "Удалить диалог?",
      icon: "trash",
      iconClass: "danger",
      html: `<p>Диалог <strong>«${A.esc(title)}»</strong> и вся его история сообщений будут удалены с этого компьютера без возможности восстановления.</p>`,
      confirmText: "Удалить диалог",
      cancelText: "Отмена",
      danger: true,
    });
    if (!ok) return;
    try {
      if (chat.activeId === id && chat.streaming) {
        const st = chat.streaming;
        chat.streaming = null;
        st.controller.abort();
      }
      await A.api(`/api/conversations/${encodeURIComponent(id)}`, { method: "DELETE" });
      S.conversations = S.conversations.filter((c) => c.id !== id);
      if (chat.activeId === id) {
        chat.activeId = null;
        chat.conversation = null;
        chat.messages = [];
        chat.error = null;
        if (S.route.name === "chat" && S.route.params && S.route.params[0]) {
          location.hash = "#/chat";
        } else if (S.route.name === "chat") {
          updateHeader();
          renderModelSelect();
          renderComposer();
          renderMessages(true);
          renderConversationList();
        }
      } else {
        renderConversationList();
      }
      A.toast("Диалог удалён.", "success", 2600);
    } catch (err) {
      A.toast(A.errorMessage(err), "error");
    }
  }

  async function changeModel(value) {
    chat.draftModel = value;
    updateKindBadge();
    updateComposerHint();
    if (chat.conversation && chat.activeId) {
      const prev = chat.conversation.model;
      chat.conversation.model = value;
      try {
        const res = await A.api(`/api/conversations/${encodeURIComponent(chat.activeId)}`, { method: "PATCH", body: { model: value } });
        chat.conversation = Object.assign({}, chat.conversation, res.conversation);
        upsertConversation(res.conversation);
        renderConversationList();
      } catch (err) {
        chat.conversation.model = prev;
        chat.draftModel = prev || defaultModel();
        renderModelSelect();
        A.toast(A.errorMessage(err), "error");
      }
    }
  }

  async function enableDemo() {
    try {
      const res = await A.api("/api/settings", { method: "PUT", body: { provider: "demo" } });
      A.applySettingsPayload(res);
      A.toast("Демо-режим включён: ответы формируются локально.", "success");
      A.rerender();
    } catch (err) {
      A.toast(A.errorMessage(err), "error");
    }
  }

  // -----------------------------------------------------------------------
  // Отрисовка представления
  // -----------------------------------------------------------------------
  function shellHtml() {
    return `<div class="chat-layout" id="chat-layout">
      <aside class="conversations-panel card" aria-label="Диалоги">
        <div class="conv-head">
          <div class="conv-head-title">Диалоги</div>
          <button type="button" class="btn btn-primary btn-sm" id="new-chat-btn" title="Начать новый диалог">${A.icon("plus")}Новый чат</button>
        </div>
        <div class="conv-search">
          ${A.icon("search")}
          <input class="input input-sm" id="conv-search" type="search" placeholder="Поиск по диалогам" autocomplete="off" aria-label="Поиск по диалогам">
        </div>
        <div class="conv-list" id="conv-list"></div>
        <div class="conv-foot">История диалогов хранится локально на этом компьютере.</div>
      </aside>
      <div class="chat-list-backdrop" data-action="close-chat-list"></div>
      <section class="chat-panel card" aria-label="Чат">
        <header class="chat-head">
          <button type="button" class="icon-btn btn-chat-list" id="chat-list-toggle" title="Диалоги" aria-label="Открыть список диалогов">${A.icon("list")}</button>
          <div class="chat-head-title" id="chat-title">Новый чат</div>
          <button type="button" class="icon-btn sm" id="rename-conv-btn" title="Переименовать диалог" aria-label="Переименовать диалог" style="display:none">${A.icon("edit")}</button>
          <div class="chat-head-tools">
            <span id="chat-kind-badge"></span>
            <select class="select" id="chat-model" aria-label="Модель"></select>
          </div>
        </header>
        <div class="messages" id="messages" aria-live="polite"></div>
        <div class="composer-wrap" id="composer-wrap"></div>
      </section>
    </div>`;
  }

  function closeMobileList() {
    chat.mobileListOpen = false;
    const layout = document.getElementById("chat-layout");
    if (layout) layout.classList.remove("mobile-list-open");
  }

  function bindShell(seq) {
    const view = document.getElementById("view");
    const layout = document.getElementById("chat-layout");
    const convList = document.getElementById("conv-list");
    const search = document.getElementById("conv-search");
    if (!view || !layout) return;

    const newBtn = document.getElementById("new-chat-btn");
    if (newBtn) newBtn.addEventListener("click", () => {
      closeMobileList();
      if (chat.streaming) stopStreaming();
      if (chat.activeId) location.hash = "#/chat";
      else {
        chat.messages = [];
        chat.error = null;
        updateHeader();
        renderMessages(true);
        const ta = document.getElementById("composer-input");
        if (ta) ta.focus();
      }
    });

    if (search) {
      search.value = chat.listFilter || "";
      search.addEventListener("input", () => {
        chat.listFilter = search.value;
        renderConversationList();
      });
    }

    if (convList) {
      convList.addEventListener("click", (e) => {
        const del = e.target.closest("[data-action='delete-conv']");
        if (del) {
          e.stopPropagation();
          deleteConversation(del.dataset.convId);
          return;
        }
        const item = e.target.closest(".conv-item");
        if (!item) return;
        const id = item.dataset.convId;
        closeMobileList();
        if (chat.activeId === id) return;
        if (chat.streaming) stopStreaming();
        location.hash = "#/chat/" + encodeURIComponent(id);
      });
      convList.addEventListener("keydown", (e) => {
        if (e.key !== "Enter" && e.key !== " ") return;
        const item = e.target.closest(".conv-item");
        if (!item || e.target.closest(".conv-delete")) return;
        e.preventDefault();
        item.click();
      });
    }

    const listToggle = document.getElementById("chat-list-toggle");
    if (listToggle) listToggle.addEventListener("click", () => {
      chat.mobileListOpen = !chat.mobileListOpen;
      layout.classList.toggle("mobile-list-open", chat.mobileListOpen);
    });

    const modelSel = document.getElementById("chat-model");
    if (modelSel) modelSel.addEventListener("change", () => changeModel(modelSel.value));

    const renameBtn = document.getElementById("rename-conv-btn");
    if (renameBtn) renameBtn.addEventListener("click", renameConversation);

    const titleEl = document.getElementById("chat-title");
    if (titleEl) titleEl.addEventListener("dblclick", renameConversation);

    const panel = layout.querySelector(".chat-panel");
    if (panel) {
      panel.addEventListener("click", (e) => {
        const actionEl = e.target.closest("[data-action]");
        if (!actionEl) return;
        const action = actionEl.dataset.action;
        if (action === "close-chat-list") { closeMobileList(); return; }
        if (action === "open-settings") { location.hash = "#/settings"; return; }
        if (action === "chat-demo") { enableDemo(); return; }
      });
    }

    const messagesEl = document.getElementById("messages");
    if (messagesEl) {
      messagesEl.addEventListener("click", async (e) => {
        const copyBtn = e.target.closest(".code-copy");
        if (copyBtn) {
          const block = copyBtn.closest(".code-block");
          const codeEl = block ? block.querySelector("code") : null;
          const ok = await A.copyText(codeEl ? codeEl.textContent : "");
          if (!ok) { A.toast("Не удалось скопировать код в буфер обмена.", "error"); return; }
          copyBtn.classList.add("copied");
          copyBtn.innerHTML = `${A.icon("check")}<span>Скопировано</span>`;
          setTimeout(() => {
            if (!copyBtn.isConnected) return;
            copyBtn.classList.remove("copied");
            copyBtn.innerHTML = `${A.icon("copy")}<span>Копировать</span>`;
          }, 1600);
          return;
        }
        const msgCopy = e.target.closest("[data-action='copy-msg']");
        if (msgCopy) {
          const msg = findMessage(msgCopy.dataset.msgId);
          if (!msg) return;
          const ok = await A.copyText(msg.content || "");
          if (!ok) { A.toast("Не удалось скопировать текст в буфер обмена.", "error"); return; }
          const label = msgCopy.querySelector("span");
          const original = label ? label.textContent : "";
          if (label) label.textContent = "Скопировано";
          msgCopy.classList.add("copied");
          setTimeout(() => {
            if (!msgCopy.isConnected) return;
            if (label) label.textContent = original;
            msgCopy.classList.remove("copied");
          }, 1600);
          return;
        }
        const suggestion = e.target.closest(".suggestion");
        if (suggestion) {
          const ta = document.getElementById("composer-input");
          if (!ta) return;
          ta.value = suggestion.dataset.prompt || "";
          autoResize(ta);
          updateSendButton();
          ta.focus();
        }
      });
      // Запоминаем, открыл ли пользователь блок размышлений вручную.
      messagesEl.addEventListener("toggle", (e) => {
        const details = e.target;
        if (!details || !details.classList || !details.classList.contains("reasoning")) return;
        const holder = details.closest(".msg");
        if (!holder) return;
        const msg = findMessage(holder.dataset.msgId);
        // Пока модель размышляет и ответа ещё нет, блок открыт автоматически — не считаем это выбором пользователя.
        if (msg && !(chat.streaming && String(chat.streaming.assistantId) === String(msg.id) && !msg.content)) {
          msg._reasoningOpen = details.open;
        }
      }, true);
    }
  }

  async function renderChat(params, seq) {
    const view = document.getElementById("view");
    if (!view) return;
    view.className = "view view-chat";
    const convId = params && params[0] ? String(params[0]) : null;
    const mySeq = ++chat.loadSeq;
    chat.mobileListOpen = false;
    chat.error = null;
    chat.loading = false;
    chat.activeId = convId;
    chat.conversation = null;
    chat.messages = [];
    chat.draftModel = defaultModel();

    view.innerHTML = shellHtml();
    bindShell(seq);
    renderConversationList();
    renderModelSelect();
    renderComposer();
    updateHeader();

    if (convId) {
      chat.loading = true;
      renderMessages();
      try {
        const [convResp, listResp] = await Promise.all([
          A.api(`/api/conversations/${encodeURIComponent(convId)}`),
          A.api("/api/conversations").catch(() => ({ conversations: S.conversations })),
        ]);
        if (chat.loadSeq !== mySeq || !isCurrent(seq)) return;
        S.conversations = listResp.conversations || [];
        const conv = convResp.conversation;
        chat.activeId = conv.id;
        chat.conversation = conv;
        chat.messages = conv.messages || [];
        chat.loading = false;
        const list = models();
        if (conv.model && list.some((m) => m.id === conv.model)) chat.draftModel = conv.model;
        else chat.draftModel = defaultModel();
        renderConversationList();
        renderModelSelect();
        updateHeader();
        renderMessages(true);
      } catch (err) {
        if (chat.loadSeq !== mySeq || !isCurrent(seq)) return;
        chat.loading = false;
        if (err instanceof A.ApiError && err.status === 404) {
          A.toast("Диалог не найден — возможно, он был удалён.", "warning");
          chat.activeId = null;
          chat.conversation = null;
          chat.messages = [];
          history.replaceState(null, "", "#/chat");
          S.route.params = [];
          renderConversationList();
          renderModelSelect();
          updateHeader();
          renderMessages(true);
          return;
        }
        chat.error = { message: A.errorMessage(err), code: "load_error" };
        renderMessages();
      }
    } else {
      renderMessages(true);
      try {
        const res = await A.api("/api/conversations");
        if (chat.loadSeq === mySeq && isCurrent(seq)) {
          S.conversations = res.conversations || [];
          renderConversationList();
        }
      } catch (_e) { /* ignore */ }
    }
  }

  function onLeave() {
    if (chat.streaming) {
      const st = chat.streaming;
      chat.streaming = null;
      try { st.controller.abort(); } catch (_e) { /* ignore */ }
    }
    clearStreamTimer();
    chat.loadSeq++;
    chat.mobileListOpen = false;
  }

  A.chat = {
    render: renderChat,
    onLeave,
    refreshList: refreshConversationsList,
    stopStreaming,
  };
})(window);
