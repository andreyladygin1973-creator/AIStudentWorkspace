/* Рабочее место ученика — оболочка, роутер, обзор, мастер настройки, Claude Code, настройки */
(function (global) {
  "use strict";
  const A = global.AIWS;
  const S = A.state;

  const ROUTE_META = {
    overview: ["Обзор", "Главная страница рабочего места"],
    chat: ["Чат с ИИ", "Диалоги с ИИ-помощником"],
    projects: ["Проекты", "Файлы, редактор кода и генерация изображений"],
    claude: ["Claude Code", "AI-агент в терминале через ваш шлюз"],
    balance: ["Баланс", "Остаток Vopros API, пополнение через СБП и история счетов"],
    settings: ["Настройки", "Подключение к ИИ, модель и параметры"],
    setup: ["Первый запуск", ""],
  };

  function isCurrent(seq, name) {
    return S.routeSeq === seq && S.route.name === name;
  }

  function routeToHash(route) {
    if (!route || route.name === "overview") return "#/overview";
    const parts = [route.name].concat((route.params || []).filter((p) => p !== undefined && p !== null && p !== ""));
    return "#/" + parts.map((p) => encodeURIComponent(String(p))).join("/");
  }

  function parseHash() {
    const raw = String(location.hash || "").replace(/^#\/?/, "");
    const pathPart = raw.split("?")[0];
    const parts = pathPart.split("/").filter(Boolean).map((s) => {
      try { return decodeURIComponent(s); } catch (_e) { return s; }
    });
    if (!parts.length) return { name: "overview", params: [] };
    const name = parts[0];
    const allowed = ["overview", "chat", "projects", "claude", "balance", "settings", "setup"];
    if (!allowed.includes(name)) return { name: "overview", params: [], unknown: parts[0] };
    return { name, params: parts.slice(1) };
  }

  // -----------------------------------------------------------------------
  // Оболочка: сайдбар, топбар, статус
  // -----------------------------------------------------------------------
  function closeSidebar() {
    S.sidebarOpen = false;
    const app = document.getElementById("app");
    if (app) app.classList.remove("sidebar-open");
  }

  function toggleSidebar() {
    S.sidebarOpen = !S.sidebarOpen;
    const app = document.getElementById("app");
    if (app) app.classList.toggle("sidebar-open", S.sidebarOpen);
  }

  function updateSidebarStatus() {
    const wrap = document.getElementById("sidebar-status");
    if (!wrap) return;
    const st = S.status;
    const meta = A.statusMeta(st);
    let html = `<div class="side-status-top"><span class="dot ${meta.dot}"></span><span>${A.esc(meta.label)}</span></div>
      <div class="side-status-text">${A.esc(meta.text)}</div>`;
    if (!st) {
      html += "";
    } else if (st.demo) {
      html += `<div class="side-status-actions"><button type="button" class="side-mini-btn" data-side-action="open-settings">${A.icon("key", "icon-sm")}Подключить шлюз</button></div>`;
    } else if (!st.configured) {
      html += `<div class="side-status-actions"><button type="button" class="side-mini-btn" data-side-action="open-settings">${A.icon("key", "icon-sm")}Указать ключ</button><button type="button" class="side-mini-btn" data-side-action="enable-demo">${A.icon("sparkles", "icon-sm")}Демо</button></div>`;
    } else {
      html += `<button type="button" class="side-status-link" data-side-action="open-settings">Настройки подключения ${A.icon("arrow-right")}</button>`;
    }
    wrap.innerHTML = html;
  }

  function updateTopbar() {
    const meta = ROUTE_META[S.route.name] || ROUTE_META.overview;
    const titleEl = document.getElementById("topbar-title");
    const subEl = document.getElementById("topbar-sub");
    const st = S.status;
    let sub = meta[1];
    if (S.route.name === "chat" && st) {
      if (st.demo) sub = "Демо-режим: локальные ответы без шлюза";
      else if (st.models && st.models.length) sub = `Модели: ${st.models.map((m) => m.label).join(", ")}${st.configured ? "" : " · ключ не задан"}`;
    } else if (S.route.name === "overview" && st) {
      sub = st.demo ? "Демо-режим · ответы формируются локально" : st.configured ? `${st.provider_label} · подключение настроено` : "Подключение не настроено";
    }
    if (titleEl) titleEl.textContent = meta[0];
    if (subEl) subEl.textContent = sub;
    const pill = document.getElementById("topbar-status");
    if (pill) {
      const sm = A.statusMeta(st);
      pill.innerHTML = `<span class="dot ${sm.dot}"></span><span class="pill-text">${A.esc(sm.label)}</span>`;
      pill.title = sm.text;
    }
    const verEl = document.getElementById("sidebar-version");
    if (verEl) verEl.textContent = "v" + (A.version || "");
  }

  function updateNav(name) {
    A.$$(".nav-item").forEach((item) => {
      const active = item.dataset.nav === name;
      item.classList.toggle("active", active);
      if (active) item.setAttribute("aria-current", "page");
      else item.removeAttribute("aria-current");
    });
  }

  A.applySettingsPayload = function (res) {
    if (!res) return;
    if (res.settings) S.settings = res.settings;
    if (res.status) S.status = res.status;
    if (res.onboarding_required !== undefined) S.onboardingRequired = !!res.onboarding_required;
    updateSidebarStatus();
    updateTopbar();
  };

  async function enableDemoMode() {
    try {
      const res = await A.api("/api/settings", { method: "PUT", body: { provider: "demo" } });
      A.applySettingsPayload(res);
      A.toast("Демо-режим включён: ответы формируются локально.", "success");
      if (S.route.name !== "setup") handleRoute();
    } catch (err) {
      A.toast(A.errorMessage(err), "error");
    }
  }

  function showFatal(message) {
    const boot = document.getElementById("boot");
    const sub = document.getElementById("boot-sub");
    if (boot) {
      boot.classList.remove("hidden");
      const spinner = boot.querySelector(".boot-spinner");
      if (spinner) spinner.classList.add("hidden");
      if (sub) {
        sub.classList.add("error");
        sub.textContent = message;
      }
    }
  }

  function showViewError(err) {
    const view = document.getElementById("view");
    if (!view) return;
    const message = A.errorMessage(err);
    view.className = "view";
    view.innerHTML = `<div class="page-narrow"><div class="card card-pad"><div class="empty-block"><div class="empty-icon">${A.icon("alert-triangle")}</div><h3 class="empty-title">Не удалось открыть раздел</h3><p>${A.esc(message)}</p><button type="button" class="btn btn-primary" id="view-reload-btn">Обновить страницу</button></div></div></div>`;
    const btn = document.getElementById("view-reload-btn");
    if (btn) btn.addEventListener("click", () => location.reload());
  }

  // -----------------------------------------------------------------------
  // Роутер
  // -----------------------------------------------------------------------
  async function handleRoute() {
    let target = parseHash();
    const prev = S.route;

    if (S.onboardingRequired && target.name !== "setup") {
      target = { name: "setup", params: [] };
      history.replaceState(null, "", "#/setup");
    } else if (!S.onboardingRequired && target.name === "setup") {
      target = { name: "overview", params: [] };
      history.replaceState(null, "", "#/overview");
    }
    if (target.unknown) {
      target = { name: "overview", params: [] };
      history.replaceState(null, "", "#/overview");
    }

    // Защита несохранённых изменений редактора при уходе с раздела «Проекты».
    if (prev.name === "projects" && target.name !== "projects" && A.projects && A.projects.hasUnsaved()) {
      const ok = await A.confirmModal({
        title: "Несохранённые изменения",
        icon: "alert-triangle",
        iconClass: "warn",
        html: "<p>В редакторе есть несохранённые изменения. Если уйти со страницы, они будут потеряны.</p>",
        confirmText: "Уйти без сохранения",
        cancelText: "Остаться",
        danger: true,
      });
      if (!ok) {
        history.replaceState(null, "", routeToHash(prev));
        return;
      }
      A.projects.discardChanges();
    }

    const prevChatId = prev.name === "chat" ? (prev.params[0] || null) : undefined;
    const nextChatId = target.name === "chat" ? (target.params[0] || null) : undefined;
    if (prev.name === "chat" && (target.name !== "chat" || prevChatId !== nextChatId)) {
      A.chat.onLeave();
    }
    if (prev.name === "projects" && target.name !== "projects") {
      A.projects.onLeave();
    }
    if (prev.name === "claude" && target.name !== "claude") {
      S.claude.loadSeq++;
    }
    if (prev.name === "balance" && target.name !== "balance") {
      S.balance.loadSeq++;
    }

    closeSidebar();
    const seq = ++S.routeSeq;
    S.route = target;
    const app = document.getElementById("app");
    if (app) app.classList.toggle("onboarding-mode", target.name === "setup");
    updateNav(target.name);
    updateTopbar();
    const view = document.getElementById("view");
    if (view) view.scrollTop = 0;
    if (view) view.focus({ preventScroll: true });
    document.title = `${(ROUTE_META[target.name] || ROUTE_META.overview)[0]} — ${A.appName}`;

    try {
      if (target.name === "setup") await renderSetupRoute(seq);
      else if (target.name === "overview") await renderOverview(seq);
      else if (target.name === "chat") await A.chat.render(target.params, seq);
      else if (target.name === "projects") await A.projects.render(target.params, seq);
      else if (target.name === "claude") await renderClaude(seq);
      else if (target.name === "balance") await renderBalance(seq);
      else if (target.name === "settings") await renderSettings(seq);
    } catch (err) {
      if (S.routeSeq !== seq) return;
      if (err instanceof A.ApiError && err.status === 401) {
        showFatal("Сессия устарела. Перезагрузите страницу (F5), чтобы продолжить.");
        return;
      }
      showViewError(err);
    }
  }

  A.rerender = function () {
    return handleRoute();
  };

  // -----------------------------------------------------------------------
  // Обзор
  // -----------------------------------------------------------------------
  function greeting() {
    const h = new Date().getHours();
    if (h < 5) return "Доброй ночи!";
    if (h < 12) return "Доброе утро!";
    if (h < 18) return "Добрый день!";
    return "Добрый вечер!";
  }

  function heroHtml() {
    const st = S.status;
    const configured = st.configured;
    const demo = st.demo;
    let eyebrow = "Рабочее место готово";
    let title = `${greeting()} Готовы учиться?`;
    let text = "Задавайте вопросы, разбирайте код, работайте с файлами и запускайте Claude Code — всё в одном локальном интерфейсе.";
    let actions = `<a class="btn btn-hero-primary btn-lg" href="#/chat">${A.icon("chat")}Открыть чат</a>
      <a class="btn btn-hero-ghost btn-lg" href="#/projects">${A.icon("folder")}Создать проект</a>`;
    if (!configured && !demo) {
      eyebrow = "Требуется настройка";
      title = "Подключите Vopros API, чтобы начать";
      text = "Вставьте API-ключ из личного кабинета — и станут доступны deepseek-flash для чата и Claude Code, а также gpt-image-2 для генерации изображений. Ключ сохранится на этом компьютере.";
      actions = `<a class="btn btn-hero-primary btn-lg" href="#/settings">${A.icon("key")}Указать API-ключ</a>
        <button type="button" class="btn btn-hero-ghost btn-lg" data-overview-action="enable-demo">${A.icon("sparkles")}Попробовать демо-режим</button>`;
    } else if (demo) {
      eyebrow = "Демо-режим";
      title = `${greeting()} Добро пожаловать!`;
      text = "Сейчас ответы формируются локально, без обращения к Vopros API. Осмотритесь, попробуйте чат и проекты, а когда будете готовы — подключите API-ключ.";
      actions = `<a class="btn btn-hero-primary btn-lg" href="#/chat">${A.icon("chat")}Открыть чат</a>
        <a class="btn btn-hero-ghost btn-lg" href="#/settings">${A.icon("key")}Подключить Vopros API</a>`;
    } else if (st.provider === "vopros") {
      eyebrow = "Vopros API подключён";
      title = `${greeting()} Готовы учиться?`;
      text = "Модель deepseek-flash отвечает в чате и помогает Claude Code, а gpt-image-2 создаёт изображения прямо в ваших проектах. Всё готово к работе.";
      actions = `<a class="btn btn-hero-primary btn-lg" href="#/chat">${A.icon("chat")}Открыть чат</a>
        <a class="btn btn-hero-ghost btn-lg" href="#/projects">${A.icon("folder")}Создать проект</a>`;
    } else {
      eyebrow = `${st.provider_label} · подключено`;
    }
    return `<section class="hero">
      <div class="hero-content">
        <div class="hero-eyebrow">${A.icon("sparkles")}<span>${A.esc(eyebrow)}</span></div>
        <h1>${A.esc(title)}</h1>
        <p>${A.esc(text)}</p>
        <div class="hero-actions">${actions}</div>
      </div>
      <div class="hero-art" aria-hidden="true">
        <div class="orb orb-a">${A.icon("chat")}</div>
        <div class="orb orb-b">${A.icon("image")}</div>
        <div class="orb orb-c">${A.icon("terminal")}</div>
        <div class="orb orb-d">${A.icon("sparkles")}</div>
      </div>
    </section>`;
  }

  function checklistHtml() {
    const st = S.status;
    const stats = S.stats || {};
    const realConnected = !!(st.configured && !st.demo);
    const hasDialog = (S.conversations || []).length > 0;
    const imageUsed = (stats.by_model || []).some((m) => m.model === "gpt-image-2");
    const customProject = (S.projects || []).some((p) => p.name !== "Мой проект");
    const triedProjects = imageUsed || customProject;
    let claudeLaunched = false;
    try { claudeLaunched = localStorage.getItem("aiws_claude_launched") === "1"; } catch (_e) { /* ignore */ }
    const steps = [
      {
        done: realConnected,
        title: "Подключите Vopros API",
        text: realConnected ? "API-ключ сохранён на диске, шлюз готов к работе." : st.demo ? "Сейчас включён демо-режим. Подключите ключ, когда захотите поработать с реальной моделью." : "Один раз вставьте API-ключ из кабинета — он сохранится на компьютере.",
        action: realConnected ? "" : `<a class="btn btn-secondary btn-sm" href="#/settings">${A.icon("key")}Настроить</a>`,
      },
      {
        done: hasDialog,
        title: "Начните первый диалог",
        text: hasDialog ? "История диалогов уже сохраняется на этом компьютере." : "Спросите deepseek-flash об учебной теме или попросите помочь с кодом.",
        action: `<a class="btn btn-secondary btn-sm" href="#/chat">${A.icon("chat")}Открыть чат</a>`,
      },
      {
        done: triedProjects,
        title: "Поработайте с проектом",
        text: triedProjects ? "Вы уже создавали файлы или изображения в проектах." : "Создайте свой проект, загрузите файл или сгенерируйте изображение в gpt-image-2.",
        action: `<a class="btn btn-secondary btn-sm" href="#/projects">${A.icon("folder")}Проекты</a>`,
      },
      {
        done: claudeLaunched,
        title: "Запустите Claude Code",
        text: claudeLaunched ? "Claude Code запускался в вашем проекте." : "Claude Code уже в комплекте — запустите его в проекте, он подключится к deepseek-flash через локальный мост.",
        action: `<a class="btn btn-secondary btn-sm" href="#/claude">${A.icon("terminal")}Claude Code</a>`,
      },
    ];
    const doneCount = steps.filter((s) => s.done).length;
    const items = steps.map((s, idx) => `<div class="check-item${s.done ? " done" : ""}">
        <div class="check-dot">${s.done ? A.icon("check") : idx + 1}</div>
        <div class="check-body"><div class="check-title">${A.esc(s.title)}</div><div class="check-text">${A.esc(s.text)}</div></div>
        ${s.action ? `<div class="check-action">${s.action}</div>` : ""}
      </div>`).join("");
    return `<div class="card card-pad">
      <div class="section-head">
        <div><div class="section-title">${A.icon("book")}С чего начать</div><div class="section-sub">Четыре шага, чтобы освоить рабочее место</div></div>
      </div>
      <div class="progress-row"><div class="progress-track"><div class="progress-bar" style="width:${Math.round((doneCount / steps.length) * 100)}%"></div></div><span class="progress-text">${doneCount} из ${steps.length}</span></div>
      <div class="check-list">${items}</div>
    </div>`;
  }

  function modelsCardHtml() {
    const st = S.status;
    const settings = S.settings || {};
    let cards = "";
    if (st.demo) {
      cards = `<div class="model-card"><div class="model-card-icon demo">${A.icon("sparkles")}</div><div class="model-card-body"><div class="model-card-name">Демо-помощник <span class="badge amber">локально</span></div><div class="model-card-id">demo-helper</div><div class="model-card-hint">Отвечает по локальным шаблонам: примеры кода, чек-лист отладки, подсказки по рабочему месту. Не требует интернета и ключа.</div></div></div>`;
    } else {
      const list = st.models || [];
      cards = list.map((m) => `<div class="model-card"><div class="model-card-icon chat">${A.icon("sparkles")}</div><div class="model-card-body"><div class="model-card-name">${A.esc(m.label)} <span class="badge accent">${A.esc(m.api_label)}</span></div><div class="model-card-id">${A.esc(m.id)}${m.id === "deepseek-flash" && st.provider === "vopros" ? " · чат и Claude Code" : ""}</div><div class="model-card-hint">${A.esc(m.hint || "")}</div></div></div>`).join("");
      if (st.supports_images) {
        cards += `<div class="model-card"><div class="model-card-icon image">${A.icon("image")}</div><div class="model-card-body"><div class="model-card-name">GPT Image 2 <span class="badge teal">Генерация изображений</span></div><div class="model-card-id">gpt-image-2</div><div class="model-card-hint">Создаёт изображения по описанию и сохраняет их прямо в выбранный проект. Размеры: 1024×1024, 1536×1024, 1024×1536.</div></div></div>`;
      }
    }
    const note = st.demo
      ? `<div class="api-note">${A.icon("info")}<span>Демо-режим удобен для знакомства с интерфейсом. Реальные модели подключаются в настройках.</span></div>`
      : `<div class="api-note">${A.icon("shield")}<span>API-ключ хранится локально в <code>data/config.json</code> и не передаётся в браузер.</span><a href="https://api.vopros-ii.ru/dashboard" target="_blank" rel="noopener noreferrer">Кабинет Vopros API ${A.icon("external", "icon-sm")}</a></div>`;
    return `<div class="card card-pad">
      <div class="section-head">
        <div><div class="section-title">${A.icon("zap")}Модели и возможности</div><div class="section-sub">Что доступно в текущем режиме</div></div>
        <a class="btn btn-ghost btn-sm" href="#/settings">${A.icon("settings")}Настроить</a>
      </div>
      <div class="models-strip">${cards}</div>
      ${note}
    </div>`;
  }

  function recentCardHtml() {
    const list = (S.conversations || []).slice(0, 5);
    const items = list.map((c) => `<button type="button" class="recent-item" data-recent-id="${A.escAttr(c.id)}">
        <span class="recent-icon">${A.icon("chat")}</span>
        <span class="recent-body"><span class="recent-title">${A.esc(c.title || "Новый чат")}</span><span class="recent-preview">${A.esc(c.preview || "Нет сообщений")}</span></span>
        <span class="recent-time">${A.esc(A.formatListTime(c.updated_at || c.created_at))}</span>
      </button>`).join("");
    return `<div class="card card-pad">
      <div class="section-head">
        <div><div class="section-title">${A.icon("clock")}Последние диалоги</div><div class="section-sub">${list.length ? "Продолжите с того места, где остановились" : "Здесь появится история ваших вопросов"}</div></div>
        <a class="btn btn-ghost btn-sm" href="#/chat">Все диалоги ${A.icon("arrow-right")}</a>
      </div>
      ${list.length ? `<div class="recent-list">${items}</div>` : `<div class="empty-block"><div class="empty-icon">${A.icon("chat")}</div><div class="empty-title">Диалогов пока нет</div><p>Начните первый диалог — он сохранится на этом компьютере и появится в списке.</p><a class="btn btn-primary btn-sm" href="#/chat">${A.icon("plus")}Начать диалог</a></div>`}
    </div>`;
  }

  function gatewayCardHtml() {
    const st = S.status;
    const stats = S.stats || {};
    const keyText = st.demo ? "не требуется" : st.key_tail ? `сохранён · ••••${st.key_tail}` : "не задан";
    const balance = stats.last_balance_usd !== null && stats.last_balance_usd !== undefined ? Number(stats.last_balance_usd) : null;
    const rows = [
      ["Режим", A.esc(st.provider_label)],
      ["Адрес шлюза", st.demo ? "—" : `<span class="mono">${A.esc(st.base_url || "—")}</span>`],
      ["Модель чата", st.demo ? "<span class=\"mono\">demo-helper</span>" : `<span class="mono">${A.esc(st.default_model || "—")}</span>`],
      ["API-ключ", A.esc(keyText)],
    ];
    if (st.supports_images) rows.push(["Изображения", '<span class="mono">gpt-image-2</span>']);
    if (!st.demo) {
      const live = S.balance && S.balance.data ? S.balance.data.balance_usd : null;
      const shown = live !== null && live !== undefined ? live : balance;
      const canTopup = st.provider === "vopros" && st.configured;
      const valueHtml = shown !== null && shown !== undefined
        ? `<strong>${A.esc(A.fmtBalanceUsd(shown))}</strong>${canTopup ? ` <a class="balance-link" href="#/balance">Пополнить ${A.icon("arrow-right", "icon-sm")}</a>` : ""}`
        : canTopup
          ? `<a class="balance-link" href="#/balance">Проверить баланс ${A.icon("arrow-right", "icon-sm")}</a>`
          : `<span class="muted">—</span>`;
      rows.push(["Баланс", valueHtml]);
    }
    return `<div class="card card-pad">
      <div class="section-head">
        <div><div class="section-title">${A.icon("server")}Подключение</div><div class="section-sub">Текущие параметры рабочего места</div></div>
        <a class="btn btn-ghost btn-sm" href="#/settings">${A.icon("edit")}Изменить</a>
      </div>
      <div class="kv-list">${rows.map(([k, v]) => `<div class="kv-row"><div class="kv-key">${A.esc(k)}</div><div class="kv-val">${v}</div></div>`).join("")}</div>
    </div>`;
  }

  function overviewHtml() {
    const stats = S.stats || {};
    const projectsCount = (S.projects || []).length;
    const convCount = (S.conversations || []).length;
    const hasCost = (stats.priced_requests || 0) > 0 || (stats.cost_usd || 0) > 0;
    const costValue = hasCost ? A.fmtUsd(stats.cost_usd) : "—";
    let costSub = S.status && S.status.demo ? "в демо-режиме не списываются" : "оценка по тарифам шлюза";
    if (stats.last_balance_usd !== null && stats.last_balance_usd !== undefined) costSub = `баланс шлюза: ${A.fmtUsd(stats.last_balance_usd)}`;
    const statCards = [
      { cls: "indigo", icon: "chat", label: "Запросов к ИИ", value: A.fmtNum(stats.requests || 0), sub: `сегодня: ${A.fmtNum(stats.today_requests || 0)} · сообщений: ${A.fmtNum(stats.messages || 0)}` },
      { cls: "teal", icon: "zap", label: "Токенов обработано", value: A.fmtNum(stats.total_tokens || 0), sub: `вход ${A.fmtNum(stats.input_tokens || 0)} · выход ${A.fmtNum(stats.output_tokens || 0)}` },
      { cls: "amber", icon: "wallet", label: "Расходы", value: costValue, sub: costSub },
      { cls: "violet", icon: "folder", label: "Проектов", value: A.fmtNum(projectsCount), sub: `диалогов: ${A.fmtNum(convCount)}` },
    ].map((c) => `<div class="card stat-card">
        <div class="stat-icon ${c.cls}">${A.icon(c.icon)}</div>
        <div class="stat-body"><div class="stat-label">${A.esc(c.label)}</div><div class="stat-value">${A.esc(c.value)}</div><div class="stat-sub" title="${A.escAttr(c.sub)}">${A.esc(c.sub)}</div></div>
      </div>`).join("");
    return `<div class="page" id="overview-page">
      ${heroHtml()}
      <div class="stats-grid">${statCards}</div>
      <div class="overview-grid">
        <div class="overview-col">${checklistHtml()}${modelsCardHtml()}</div>
        <div class="overview-col">${recentCardHtml()}${gatewayCardHtml()}</div>
      </div>
    </div>`;
  }

  async function renderOverview(seq) {
    const view = document.getElementById("view");
    if (!view) return;
    view.className = "view";
    const hasCache = !!(S.stats && S.settings);
    if (!hasCache) view.innerHTML = '<div class="chat-loading" style="min-height:50vh"><span class="spinner"></span>Загружаем обзор…</div>';
    try {
      const st = S.status || {};
      const wantBalance = st.provider === "vopros" && st.configured;
      const tasks = [A.api("/api/stats"), A.api("/api/conversations")];
      if (wantBalance) tasks.push(A.api("/api/balance").catch(() => null));
      const [statsRes, convRes, balRes] = await Promise.all(tasks);
      if (!isCurrent(seq, "overview")) return;
      S.stats = statsRes.stats || S.stats;
      S.conversations = convRes.conversations || [];
      if (wantBalance) {
        if (balRes && balRes.balance) {
          S.balance.data = balRes.balance;
          S.balance.fetchedAt = balRes.fetched_at || null;
          S.balance.error = null;
          S.balance.initialized = true;
          if (balRes.payments) S.balance.payments = balRes.payments;
          if (S.stats) {
            S.stats.last_balance_usd = balRes.balance.balance_usd;
            S.stats.balance_checked_at = balRes.fetched_at || null;
          }
        }
      }
    } catch (err) {
      if (!isCurrent(seq, "overview")) return;
      if (!hasCache) {
        view.innerHTML = `<div class="page-narrow"><div class="card card-pad"><div class="empty-block"><div class="empty-icon">${A.icon("alert-triangle")}</div><div class="empty-title">Не удалось загрузить обзор</div><p>${A.esc(A.errorMessage(err))}</p></div></div></div>`;
        return;
      }
      A.toast(A.errorMessage(err), "error");
    }
    view.innerHTML = overviewHtml();
    bindOverviewEvents();
  }

  function bindOverviewEvents() {
    const page = document.getElementById("overview-page");
    if (!page) return;
    page.addEventListener("click", (e) => {
      const action = e.target.closest("[data-overview-action]");
      if (action && action.dataset.overviewAction === "enable-demo") {
        enableDemoMode();
        return;
      }
      const recent = e.target.closest("[data-recent-id]");
      if (recent) {
        location.hash = "#/chat/" + encodeURIComponent(recent.dataset.recentId);
      }
    });
  }

  // -----------------------------------------------------------------------
  // Мастер первого запуска
  // -----------------------------------------------------------------------
  async function renderSetupRoute(seq) {
    const view = document.getElementById("view");
    if (!view) return;
    view.className = "view view-setup";
    const mode = S.onboarding.mode === "key" ? "key" : "code";
    const activeCode = mode === "code";
    view.innerHTML = `<div class="setup-layout">
      <div class="setup-shell">
        <aside class="setup-side">
          <div class="setup-brand">
            <span class="brand-logo" aria-hidden="true">
              <svg viewBox="0 0 40 40"><defs><linearGradient id="setupGrad" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#818cf8"/><stop offset="1" stop-color="#22d3ee"/></linearGradient></defs><rect width="40" height="40" rx="12" fill="url(#setupGrad)"/><path d="M11 14.5C11 12.6 12.6 11 14.5 11h11c1.9 0 3.5 1.6 3.5 3.5v7c0 1.9-1.6 3.5-3.5 3.5H21l-5.2 4v-4h-1.3C12.6 25 11 23.4 11 21.5v-7Z" fill="#fff" fill-opacity=".95"/><path d="M20 13.2l1.35 3.05 3.05 1.35-3.05 1.35L20 22.1l-1.35-3.15-3.05-1.35 3.05-1.35L20 13.2Z" fill="#4f46e5"/></svg>
            </span>
            <div><div class="setup-brand-name">Рабочее место ученика</div><div class="setup-brand-sub">первый запуск · версия ${A.esc(A.version || "")}</div></div>
          </div>
          <h1>Всё для учёбы с ИИ — на одном компьютере</h1>
          <p>Введите код активации с карточки ученика — рабочее место само получит аккаунт, API-ключ и стартовый баланс. Регистрация и личный кабинет не нужны.</p>
          <div class="setup-features">
            <div class="setup-feature"><div class="setup-feature-icon">${A.icon("chat")}</div><div><div class="setup-feature-title">Чат с DeepSeek Flash</div><div class="setup-feature-text">Ответы со стримингом, размышления модели и история диалогов</div></div></div>
            <div class="setup-feature"><div class="setup-feature-icon">${A.icon("folder")}</div><div><div class="setup-feature-title">Проекты и редактор кода</div><div class="setup-feature-text">Файлы, папки, загрузка, экспорт в ZIP — всё хранится локально</div></div></div>
            <div class="setup-feature"><div class="setup-feature-icon">${A.icon("image")}</div><div><div class="setup-feature-title">Изображения GPT Image 2</div><div class="setup-feature-text">Генерация картинок по описанию прямо в папку проекта</div></div></div>
            <div class="setup-feature"><div class="setup-feature-icon">${A.icon("terminal")}</div><div><div class="setup-feature-title">Claude Code в терминале</div><div class="setup-feature-text">Локальный мост к DeepSeek Flash — ключ шлюза не покидает сервер</div></div></div>
          </div>
          <div class="setup-local-note">${A.icon("shield")}<span>Ключ, полученный по коду активации, хранится только на вашем компьютере в папке <code>data</code> и не показывается в браузере.</span></div>
        </aside>
        <section class="setup-main">
          <div class="setup-step-badge">${A.icon("key")}Шаг 1 из 1</div>
          <h2 id="setup-title">${activeCode ? "Начните работу по коду активации" : "Подключите Vopros API по ключу"}</h2>
          <p id="setup-lead">${activeCode ? "Введите код с карточки ученика — мы обменяем его на аккаунт и API-ключ, проверим подключение и сохраним ключ на диск. Вводить ключ вручную не нужно." : "Вставьте API-ключ из личного кабинета. Мы проверим его и сохраним на диск ученика — вводить его при каждом запуске не придётся."}</p>
          <div class="setup-tabs" role="tablist" aria-label="Способ подключения">
            <button type="button" class="setup-tab${activeCode ? " active" : ""}" id="setup-tab-code" role="tab" aria-selected="${activeCode ? "true" : "false"}" aria-controls="setup-panel-code" data-setup-tab="code">${A.icon("key")}Код активации</button>
            <button type="button" class="setup-tab${activeCode ? "" : " active"}" id="setup-tab-key" role="tab" aria-selected="${activeCode ? "false" : "true"}" aria-controls="setup-panel-key" data-setup-tab="key">${A.icon("server")}У меня есть API-ключ</button>
          </div>
          <div class="setup-error" id="setup-error" role="alert">${A.icon("alert-circle")}<span id="setup-error-text"></span></div>
          <div class="setup-panel" id="setup-panel-code" role="tabpanel" aria-labelledby="setup-tab-code"${activeCode ? "" : " hidden"}>
            <div class="field">
              <div class="key-label-row">
                <label class="label" for="setup-code">Код активации</label>
                <a class="setup-link" id="setup-feedback-link" href="https://api.vopros-ii.ru/#feedback" target="_blank" rel="noopener noreferrer">Нужен код? Запросить ${A.icon("external")}</a>
              </div>
              <div class="input-wrap">
                <input class="input mono setup-code-input" id="setup-code" type="text" placeholder="7K4M-9QRT-2XW8" autocomplete="off" spellcheck="false" autocapitalize="characters" aria-describedby="setup-code-hint">
              </div>
              <div class="hint" id="setup-code-hint">Регистр, дефисы и пробелы не важны. Код выдаёт преподаватель; если кода нет, запросите его по ссылке «Нужен код? Запросить».</div>
            </div>
            <div class="field">
              <label class="label" for="setup-name">Имя и фамилия <span class="label-optional">необязательно</span></label>
              <input class="input" id="setup-name" type="text" placeholder="Иван Петров" autocomplete="name" maxlength="120" aria-describedby="setup-name-hint">
              <div class="hint" id="setup-name-hint">Из имени составится логин аккаунта, а преподаватель увидит, кто активировал код.</div>
            </div>
          </div>
          <div class="setup-panel" id="setup-panel-key" role="tabpanel" aria-labelledby="setup-tab-key"${activeCode ? " hidden" : ""}>
            <div class="field">
              <div class="key-label-row">
                <label class="label" for="setup-key">API-ключ</label>
                <a class="setup-link" href="https://api.vopros-ii.ru/dashboard" target="_blank" rel="noopener noreferrer">Получить ключ в кабинете ${A.icon("external")}</a>
              </div>
              <div class="input-wrap">
                <input class="input mono" id="setup-key" type="password" placeholder="sk-api-…" autocomplete="off" spellcheck="false" autocapitalize="off" aria-describedby="setup-key-hint">
                <button type="button" class="icon-btn input-action" id="setup-key-toggle" aria-label="Показать ключ" title="Показать или скрыть ключ">${A.icon("eye")}</button>
              </div>
              <div class="hint" id="setup-key-hint">Ключ создаётся в кабинете Vopros API и показывается один раз. Формат: <code>sk-api-…</code>. Способ подходит, если преподаватель выдал ключ вручную.</div>
            </div>
          </div>
          <div class="setup-actions">
            <button type="button" class="btn btn-primary btn-lg btn-block" id="setup-submit">${activeCode ? `${A.icon("key")}Активировать и начать` : `${A.icon("shield")}Проверить ключ и начать`}</button>
          </div>
          <button type="button" class="setup-skip" id="setup-skip">Продолжить в демо-режиме, без кода и ключа</button>
          <div class="setup-footnote">${A.icon("info")}<span id="setup-footnote-text">${activeCode ? "Нажимая «Активировать и начать», вы обмениваете код на аккаунт и API-ключ. Ключ сохранится только на этом компьютере." : "Нажимая «Проверить ключ и начать», вы сохраняете настройки локально. После проверки откроется обзор рабочего места."}</span></div>
        </section>
      </div>
    </div>`;

    const codeInput = document.getElementById("setup-code");
    const nameInput = document.getElementById("setup-name");
    const keyInput = document.getElementById("setup-key");
    const toggle = document.getElementById("setup-key-toggle");
    const submitBtn = document.getElementById("setup-submit");
    const skipBtn = document.getElementById("setup-skip");
    const errorBox = document.getElementById("setup-error");
    const errorText = document.getElementById("setup-error-text");
    const tabCode = document.getElementById("setup-tab-code");
    const tabKey = document.getElementById("setup-tab-key");
    const panelCode = document.getElementById("setup-panel-code");
    const panelKey = document.getElementById("setup-panel-key");
    const titleEl = document.getElementById("setup-title");
    const leadEl = document.getElementById("setup-lead");
    const footnoteText = document.getElementById("setup-footnote-text");
    let busy = false;

    const showError = (msg) => {
      errorText.textContent = msg || "";
      errorBox.classList.toggle("show", !!msg);
      if (msg) errorBox.scrollIntoView({ block: "nearest", behavior: "smooth" });
    };
    const applyModeUi = () => {
      const isCode = S.onboarding.mode !== "key";
      tabCode.classList.toggle("active", isCode);
      tabKey.classList.toggle("active", !isCode);
      tabCode.setAttribute("aria-selected", isCode ? "true" : "false");
      tabKey.setAttribute("aria-selected", !isCode ? "true" : "false");
      panelCode.hidden = !isCode;
      panelKey.hidden = isCode;
      titleEl.textContent = isCode ? "Начните работу по коду активации" : "Подключите Vopros API по ключу";
      leadEl.textContent = isCode
        ? "Введите код с карточки ученика — мы обменяем его на аккаунт и API-ключ, проверим подключение и сохраним ключ на диск. Вводить ключ вручную не нужно."
        : "Вставьте API-ключ из личного кабинета. Мы проверим его и сохраним на диск ученика — вводить его при каждом запуске не придётся.";
      submitBtn.innerHTML = isCode ? `${A.icon("key")}Активировать и начать` : `${A.icon("shield")}Проверить ключ и начать`;
      footnoteText.textContent = isCode
        ? "Нажимая «Активировать и начать», вы обмениваете код на аккаунт и API-ключ. Ключ сохранится только на этом компьютере."
        : "Нажимая «Проверить ключ и начать», вы сохраняете настройки локально. После проверки откроется обзор рабочего места.";
    };
    const setMode = (next) => {
      if (busy) return;
      S.onboarding.mode = next === "key" ? "key" : "code";
      showError("");
      applyModeUi();
      const target = S.onboarding.mode === "key" ? keyInput : codeInput;
      setTimeout(() => { try { target.focus({ preventScroll: true }); } catch (_e) { /* ignore */ } }, 30);
    };
    const setBusy = (on, label) => {
      busy = on;
      submitBtn.disabled = on;
      skipBtn.disabled = on;
      keyInput.disabled = on;
      codeInput.disabled = on;
      nameInput.disabled = on;
      toggle.disabled = on;
      tabCode.disabled = on;
      tabKey.disabled = on;
      if (on) {
        submitBtn.innerHTML = `<span class="spinner" style="width:16px;height:16px;border-width:2px;border-top-color:#fff;border-color:rgba(255,255,255,.35)"></span>${A.esc(label || "Проверяю…")}`;
      } else {
        applyModeUi();
      }
    };
    toggle.addEventListener("click", () => {
      if (busy) return;
      const show = keyInput.type === "password";
      keyInput.type = show ? "text" : "password";
      toggle.innerHTML = A.icon(show ? "eye-off" : "eye");
      toggle.setAttribute("aria-label", show ? "Скрыть ключ" : "Показать ключ");
      keyInput.focus();
    });
    [codeInput, keyInput, nameInput].forEach((input) => {
      input.addEventListener("input", () => { if (errorBox.classList.contains("show")) showError(""); });
    });
    tabCode.addEventListener("click", () => setMode("code"));
    tabKey.addEventListener("click", () => setMode("key"));

    const finishSetup = async (message, tone, duration) => {
      A.toast(message, tone, duration);
      if (location.hash === "#/setup" || !location.hash) history.replaceState(null, "", "#/overview");
      await handleRoute();
    };

    const submit = async () => {
      if (busy) return;
      const isCode = S.onboarding.mode !== "key";
      if (isCode) {
        const code = codeInput.value.trim();
        if (!code) {
          showError("Введите код активации с карточки ученика. Если кода нет, запросите его у преподавателя или откройте вкладку «У меня есть API-ключ».");
          codeInput.focus();
          return;
        }
        showError("");
        setBusy(true, "Активирую код…");
        try {
          const res = await A.api("/api/onboarding/redeem", {
            method: "POST",
            body: { code: code, name: nameInput.value.trim() },
          });
          const info = res.onboarding || {};
          A.applySettingsPayload(res);
          S.onboardingRequired = false;
          S.onboarding.error = "";
          if (S.stats) {
            S.stats.last_balance_usd = info.balance_usd;
            S.stats.balance_checked_at = new Date().toISOString();
          }
          if (S.balance) {
            S.balance.data = null;
            S.balance.fetchedAt = null;
            S.balance.tracker = null;
          }
          try { localStorage.removeItem("aiws_topup_tracker"); } catch (_e) { /* ignore */ }
          cancelTopupWatch();
          closePayPopup();
          S.claude.status = null;
          setBusy(false);
          const inviteLabel = info.invite && info.invite.label ? ` (${info.invite.label})` : "";
          const who = info.username ? `@${info.username}` : "ученик";
          const balanceText = info.balance_usd !== null && info.balance_usd !== undefined
            ? `${info.existing ? ", баланс" : ", стартовый баланс"} ${A.fmtBalanceUsd(info.balance_usd)}`
            : "";
          const message = info.existing
            ? `Устройство уже активировано: аккаунт ${who}${inviteLabel}${balanceText}. Ключ обновлён.`
            : `Код активирован: аккаунт ${who}${inviteLabel}${balanceText}.`;
          await finishSetup(message, "success", 6500);
        } catch (err) {
          setBusy(false);
          showError(A.errorMessage(err));
          codeInput.focus();
        }
        return;
      }

      const key = keyInput.value.trim();
      if (!key) {
        showError("Вставьте API-ключ Vopros API. Его можно получить в личном кабинете или запросить у преподавателя.");
        keyInput.focus();
        return;
      }
      showError("");
      setBusy(true, "Проверяю ключ…");
      const payload = {
        provider: "vopros",
        api_key: key,
        setup_complete: true,
      };
      try {
        const testRes = await A.api("/api/settings/test", { method: "POST", body: payload });
        const result = testRes.result || {};
        if (!result.ok && !result.warning) {
          setBusy(false);
          showError(result.message || "Не удалось подключиться к шлюзу. Проверьте ключ и базовый URL.");
          keyInput.focus();
          return;
        }
        setBusy(true, "Сохраняю настройки…");
        const saved = await A.api("/api/settings", { method: "PUT", body: payload });
        A.applySettingsPayload(saved);
        S.onboardingRequired = false;
        S.onboarding.error = "";
        if (S.balance) {
          S.balance.data = null;
          S.balance.fetchedAt = null;
          S.balance.tracker = null;
        }
        try { localStorage.removeItem("aiws_topup_tracker"); } catch (_e) { /* ignore */ }
        cancelTopupWatch();
        closePayPopup();
        S.claude.status = null;
        setBusy(false);
        await finishSetup(
          result.warning ? (result.message || "Ключ сохранён, но список моделей недоступен.") : "Ключ сохранён. Подключение к Vopros API работает.",
          result.warning ? "warning" : "success",
          result.warning ? 6000 : 4200
        );
      } catch (err) {
        setBusy(false);
        showError(A.errorMessage(err));
        keyInput.focus();
      }
    };
    submitBtn.addEventListener("click", submit);
    [codeInput, nameInput, keyInput].forEach((input) => {
      input.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); submit(); } });
    });

    skipBtn.addEventListener("click", async () => {
      if (busy) return;
      showError("");
      setBusy(true, "Включаю демо-режим…");
      try {
        const saved = await A.api("/api/settings", { method: "PUT", body: { provider: "demo", setup_complete: true } });
        A.applySettingsPayload(saved);
        S.onboardingRequired = false;
        setBusy(false);
        await finishSetup("Демо-режим включён. API-ключ можно добавить позже в настройках.", "success", 4600);
      } catch (err) {
        setBusy(false);
        showError(A.errorMessage(err));
      }
    });
    applyModeUi();
    setTimeout(() => {
      const target = S.onboarding.mode === "key" ? keyInput : codeInput;
      try { target.focus({ preventScroll: true }); } catch (_e) { /* ignore */ }
    }, 60);
  }

  // -----------------------------------------------------------------------
  // Claude Code
  // -----------------------------------------------------------------------
  function dataTable(rows) {
    return rows.map(([k, v]) => `<div class="kv-row"><div class="kv-key">${A.esc(k)}</div><div class="kv-val">${v}</div></div>`).join("");
  }

  function envPreviewHtml(gw) {
    const preview = gw.preview || {};
    const lines = Object.entries(preview).map(([k, v]) => `<span class="env-key">${A.esc(k)}</span>=${A.esc(v)}`).join("\n");
    const comment = gw.transport === "bridge"
      ? "\n# ключ Vopros API процессу не передаётся: его использует локальный мост"
      : "\n# запросы идут напрямую в Anthropic-совместимый шлюз";
    return `<div class="env-preview">${lines}<span class="env-comment">${comment}</span></div>`;
  }

  function claudeModelOptions(current) {
    const list = ((S.status && S.status.models) || []).map((m) => m.id);
    if (current && !list.includes(current)) list.push(current);
    if (!list.length) list.push("deepseek-flash");
    return list;
  }

  function claudeHtml(status) {
    const gw = status.gateway || (S.settings && S.settings.claude_gateway) || {};
    const installed = !!status.installed;
    const bundled = !!status.bundled;
    const supported = !!gw.supported;
    const ready = !!gw.ready;
    const vopros = S.status && S.status.provider === "vopros";
    const projects = S.projects || [];
    const selectedProjectId = S.claude.selectedProjectId && projects.some((p) => p.id === S.claude.selectedProjectId) ? S.claude.selectedProjectId : (projects[0] ? projects[0].id : "");
    S.claude.selectedProjectId = selectedProjectId || null;
    const claudeModel = (S.settings && S.settings.claude_model) || status.claude_model || "deepseek-flash";
    const modelsForSelect = claudeModelOptions(claudeModel);
    const canLaunch = installed && supported && ready && !!selectedProjectId;
    const canWrite = supported && ready && !!selectedProjectId;

    const installBlock = installed ? "" : `<div style="padding:2px 24px 22px">
      <div class="callout warn" style="margin-bottom:14px">${A.icon("info")}<div><strong>Файл Claude Code CLI не найден (папка <code>claude\\claude.exe</code>).</strong> Обычно портативный Claude Code уже входит в комплект рабочего места. Если папку <code>claude</code> удалили, восстановите её из архива или установите CLI способом ниже, затем нажмите «Проверить снова».</div></div>
      <div class="step-title">Способ 1 — вернуть файлы из архива рабочего места</div>
      <div class="hint" style="margin-bottom:12px">Скопируйте папку <code>claude</code> из ZIP-архива в папку программы (рядом с <code>app</code> и <code>runtime</code>) и нажмите «Проверить снова». Node.js и права администратора не нужны.</div>
      <div class="step-title">Способ 2 — через npm (нужен Node.js 18+)</div>
      <div class="cmd-box"><code>npm install -g @anthropic-ai/claude-code</code><button type="button" class="icon-btn" data-copy-cmd title="Скопировать команду" aria-label="Скопировать команду">${A.icon("copy")}</button></div>
      <div class="hint mt-12">Способ через npm работает через реестр npm и не зависит от доступности сайта claude.ai. После установки перезапустите рабочее место. Документация: <a href="https://docs.claude.com/en/docs/claude-code/setup" target="_blank" rel="noopener noreferrer">docs.claude.com — Claude Code setup ${A.icon("external", "icon-sm")}</a></div>
    </div>`;

    let gatewayBlock = "";
    if (!supported) {
      gatewayBlock = `<div class="callout warn">${A.icon("alert-triangle")}<div><strong>Claude Code недоступен в текущем режиме.</strong><br>${A.esc(gw.reason || "Переключитесь на режим Vopros API или Anthropic Messages API.")}<div class="mt-8"><a class="btn btn-secondary btn-sm" href="#/settings">${A.icon("settings")}Открыть настройки</a></div></div></div>`;
    } else if (!ready) {
      gatewayBlock = `<div class="callout warn">${A.icon("alert-triangle")}<div><strong>Подключение ещё не готово.</strong><br>${A.esc(gw.reason || "Проверьте настройки подключения.")}<div class="mt-8"><a class="btn btn-secondary btn-sm" href="#/settings">${A.icon("key")}Открыть настройки</a></div></div></div>`;
    } else {
      const transportText = gw.transport === "bridge"
        ? "локальный мост на этом компьютере → Vopros API"
        : "напрямую в Anthropic-совместимый шлюз";
      gatewayBlock = `
        <div class="claude-project-row">
          <div class="field">
            <label class="label" for="claude-project-select">Проект для запуска</label>
            ${projects.length
              ? `<select class="select" id="claude-project-select">${projects.map((p) => `<option value="${A.escAttr(p.id)}"${p.id === selectedProjectId ? " selected" : ""}>${A.esc(p.name)}</option>`).join("")}</select>`
              : `<div class="callout">${A.icon("info")}<div>Проектов пока нет. <a href="#/projects">Создайте проект</a>, чтобы запустить в нём Claude Code.</div></div>`}
          </div>
          <div class="field">
            <label class="label" for="claude-model-select">Модель для Claude Code</label>
            <select class="select" id="claude-model-select">${modelsForSelect.map((m) => `<option value="${A.escAttr(m)}"${m === claudeModel ? " selected" : ""}>${A.esc(m)}</option>`).join("")}</select>
          </div>
        </div>
        <div class="claude-launch-actions">
          <button type="button" class="btn btn-primary btn-lg" id="claude-launch-btn"${canLaunch ? "" : " disabled"}>${A.icon("terminal")}${installed ? "Запустить Claude Code" : "Сначала установите Claude Code"}</button>
          <button type="button" class="btn btn-secondary btn-lg" id="claude-write-settings-btn"${canWrite ? "" : " disabled"}>${A.icon("save")}Записать .claude/settings.local.json</button>
        </div>
        <div class="hint mt-12">Один запуск открывает одно отдельное окно консоли с рабочим каталогом выбранного проекта; после выхода из Claude Code (команда <code>/exit</code> или закрытие окна) оно закрывается. Переменные окружения передаются только этому процессу и не меняют системные настройки Windows.</div>
        ${ready ? `<div class="settings-subhead" style="margin-top:18px">${A.icon("key")}Переменные окружения процесса</div>${envPreviewHtml(gw)}` : ""}
        <div class="callout mt-12">${A.icon("info")}<div>${gw.transport === "bridge"
          ? "Claude Code отправляет запросы в Anthropic-совместимом формате на локальный мост этого рабочего места. Мост переводит их в <code>/v1/chat/completions</code> Vopros API с моделью <code>" + A.esc(gw.model || claudeModel) + "</code> и сам использует сохранённый API-ключ. Процесс Claude Code получает только отдельный токен моста."
          : "Claude Code отправляет запросы напрямую в Anthropic-совместимый эндпоинт <code>/v1/messages</code> вашего шлюза."}</div></div>`;
    }

    const transportLabel = gw.transport === "bridge" ? "Локальный мост" : gw.transport === "direct" ? "Напрямую" : "—";
    const cliValue = installed
      ? `${bundled ? "в комплекте" : "установлен отдельно"}${status.version ? ` · <span class="mono">${A.esc(status.version)}</span>` : ""}`
      : '<span style="color:var(--red)">не найден</span>';
    const connectRows = [
      ["Режим", A.esc((S.status && S.status.provider_label) || "—")],
      ["Транспорт", A.esc(transportLabel)],
      ["Адрес", gw.ready ? `<span class="mono">${A.esc(gw.base_url)}</span>` : "—"],
      ["Upstream", gw.ready ? `<span class="mono">${A.esc(gw.transport === "bridge" ? (gw.upstream_url || "Vopros API") + " · /v1/chat/completions" : gw.base_url + " · /v1/messages")}</span>` : "—"],
      ["Модель", gw.ready ? `<span class="mono">${A.esc(gw.model || claudeModel)}</span>` : "—"],
      ["CLI", cliValue],
      ["Статус", supported && ready ? '<span class="badge green">Готово к запуску</span>' : `<span class="badge ${supported ? "amber" : "red"}">${supported ? "Не настроено" : "Недоступно"}</span>`],
    ];

    const heroTitle = bundled ? "Claude Code в комплекте" : `Claude Code ${installed ? "обнаружен" : "не найден"}`;
    const heroBadge = bundled
      ? '<span class="badge green">Портативный</span>'
      : installed
        ? '<span class="badge green">Установлен</span>'
        : '<span class="badge amber">Не найден</span>';
    const heroText = installed
      ? (bundled
        ? `Портативный CLI уже входит в рабочее место${status.version ? ` · версия <strong>${A.esc(status.version)}</strong>` : ""}. Устанавливать ничего не нужно: выберите проект и нажмите «Запустить Claude Code» — он будет работать с файлами проекта и отвечать через ваш шлюз.`
        : `CLI готов к работе${status.version ? ` · версия <strong>${A.esc(status.version)}</strong>` : ""}. Запустите агента в выбранном проекте — он будет работать с файлами этой папки и отвечать через ваш шлюз.`)
      : "Claude Code — AI-агент для работы с кодом и файлами прямо из терминала. В комплект рабочего места уже входит портативный CLI; если файлы удалены, восстановите папку claude из архива.";

    return `<div class="page">
      <div class="card agent-status">
        <div class="agent-hero">
          <div class="agent-icon" aria-hidden="true">${A.icon("terminal")}</div>
          <div class="agent-hero-body">
            <div class="agent-hero-title">${heroTitle} ${heroBadge}</div>
            <div class="agent-hero-text">${heroText}</div>
            ${installed && status.path ? `<div class="agent-path">${A.esc(status.path)}</div>` : ""}
            ${installed && status.version_error ? `<div class="hint mt-8" style="color:var(--amber)">${A.esc(status.version_error)}</div>` : ""}
          </div>
          <div class="agent-hero-actions">
            <button type="button" class="btn btn-secondary" id="claude-rescan-btn">${A.icon("refresh")}Проверить снова</button>
          </div>
        </div>
        ${installBlock}
      </div>
      <div class="claude-grid">
        <div class="claude-col">
          <div class="card card-pad">
            <div class="section-head">
              <div><div class="section-title">${A.icon("terminal")}Запуск в проекте</div><div class="section-sub">Отдельное окно консоли с настроенным окружением</div></div>
            </div>
            ${gatewayBlock}
          </div>
          <div class="card card-pad">
            <div class="section-head"><div><div class="section-title">${A.icon("book")}Как это работает</div></div></div>
            <div class="steps">
              <div class="step"><div class="step-num">1</div><div><div class="step-title">Claude Code запускается в папке проекта</div><div class="step-text">Он видит файлы выбранного проекта и может читать, создавать и изменять их по вашим задачам.</div></div></div>
              <div class="step"><div class="step-num">2</div><div><div class="step-title">Запросы идут через настроенный транспорт</div><div class="step-text">${vopros ? "Локальный мост переводит Anthropic Messages API в Chat Completions Vopros API и добавляет инструменты (tools), поэтому агент умеет работать с файлами." : "Claude Code сам отправляет запросы в Anthropic-совместимый эндпоинт вашего шлюза."}</div></div></div>
              <div class="step"><div class="step-num">3</div><div><div class="step-title">Расход учитывается шлюзом</div><div class="step-text">Каждый запрос тарифицируется на стороне Vopros API, а локальная статистика рабочего места показывает токены и оценку расходов.</div></div></div>
            </div>
          </div>
        </div>
        <div class="claude-col">
          <div class="card card-pad">
            <div class="section-head"><div><div class="section-title">${A.icon("plug")}Подключение</div></div><a class="btn btn-ghost btn-sm" href="#/settings">${A.icon("settings")}Настройки</a></div>
            <div class="kv-list">${dataTable(connectRows)}</div>
          </div>
          <div class="card card-pad">
            <div class="section-head"><div><div class="section-title">${A.icon("shield")}Полезно знать</div></div></div>
            <div class="steps">
              <div class="step"><div class="step-num">${A.icon("check", "icon-sm")}</div><div><div class="step-title">Ключ шлюза остаётся на сервере</div><div class="step-text">${gw.transport === "bridge" ? "В режиме Vopros API процесс Claude Code не получает ваш sk-api-ключ: мост сам обращается к шлюзу." : "Внешний шлюз получает запросы напрямую с вашим ключом."}</div></div></div>
              <div class="step"><div class="step-num">${A.icon("check", "icon-sm")}</div><div><div class="step-title">Системные переменные не меняются</div><div class="step-text">Окружение передаётся только запущенному процессу Claude Code.</div></div></div>
              <div class="step"><div class="step-num">${A.icon("alert-triangle", "icon-sm")}</div><div><div class="step-title">Файл настроек содержит секрет</div><div class="step-text"><code>.claude/settings.local.json</code> хранит токен в открытом виде внутри папки проекта. Не публикуйте его и не добавляйте в Git — при экспорте проекта в ZIP папка <code>.claude</code> исключается.</div></div></div>
              <div class="step"><div class="step-num">${A.icon("info", "icon-sm")}</div><div><div class="step-title">Диалоги агента — в его окне</div><div class="step-text">Сессии Claude Code не попадают в историю чата, но их запросы учитываются в статистике токенов и расходов.</div></div></div>
            </div>
          </div>
        </div>
      </div>
    </div>`;
  }

  async function renderClaude(seq) {
    const view = document.getElementById("view");
    if (!view) return;
    view.className = "view";
    if (!S.claude.status) {
      view.innerHTML = '<div class="chat-loading" style="min-height:50vh"><span class="spinner"></span>Проверяем Claude Code и подключение…</div>';
    } else {
      view.innerHTML = claudeHtml(S.claude.status);
      bindClaudeEvents(seq);
    }
    const mySeq = ++S.claude.loadSeq;
    try {
      const [status, projectsRes] = await Promise.all([
        A.api("/api/claude/status"),
        A.api("/api/projects").catch(() => ({ projects: S.projects })),
      ]);
      if (seq !== undefined && !isCurrent(seq, "claude")) return;
      if (S.claude.loadSeq !== mySeq) return;
      S.projects = projectsRes.projects || S.projects;
      S.claude.status = status;
      S.claude.error = null;
      if (status.gateway) {
        if (S.status) S.status.claude_gateway = status.gateway;
        if (S.settings) S.settings.claude_gateway = status.gateway;
      }
      view.innerHTML = claudeHtml(status);
      bindClaudeEvents(seq);
    } catch (err) {
      if (seq !== undefined && !isCurrent(seq, "claude")) return;
      if (S.claude.status) {
        A.toast(A.errorMessage(err), "error");
      } else {
        view.innerHTML = `<div class="page-narrow"><div class="card card-pad"><div class="empty-block"><div class="empty-icon">${A.icon("alert-triangle")}</div><div class="empty-title">Не удалось проверить Claude Code</div><p>${A.esc(A.errorMessage(err))}</p><button type="button" class="btn btn-primary" id="claude-retry-btn">${A.icon("refresh")}Повторить</button></div></div></div>`;
        const btn = document.getElementById("claude-retry-btn");
        if (btn) btn.addEventListener("click", () => { S.claude.status = null; renderClaude(seq); });
      }
    }
  }

  function bindClaudeEvents(seq) {
    const view = document.getElementById("view");
    if (!view) return;
    const rescan = document.getElementById("claude-rescan-btn");
    if (rescan) rescan.addEventListener("click", async () => {
      if (rescan.disabled) return;
      rescan.disabled = true;
      rescan.innerHTML = '<span class="spinner" style="width:15px;height:15px"></span>Проверяю…';
      try {
        const status = await A.api("/api/claude/status?refresh=1");
        S.claude.status = status;
        A.toast(
          status.installed
            ? (status.bundled ? "Claude Code из комплекта готов к работе." : "Claude Code обнаружен.")
            : "Claude Code не найден. Восстановите папку claude из архива рабочего места.",
          status.installed ? "success" : "warning", 3600
        );
        updateSidebarStatus();
        updateTopbar();
        if (isCurrent(seq, "claude")) {
          view.innerHTML = claudeHtml(status);
          bindClaudeEvents(seq);
        }
      } catch (err) {
        A.toast(A.errorMessage(err), "error");
        if (isCurrent(seq, "claude")) {
          rescan.disabled = false;
          rescan.innerHTML = `${A.icon("refresh")}Проверить снова`;
        }
      }
    });

    const projectSel = document.getElementById("claude-project-select");
    if (projectSel) projectSel.addEventListener("change", () => { S.claude.selectedProjectId = projectSel.value; });

    const modelSel = document.getElementById("claude-model-select");
    if (modelSel) modelSel.addEventListener("change", async () => {
      const value = modelSel.value;
      modelSel.disabled = true;
      try {
        const res = await A.api("/api/settings", { method: "PUT", body: { claude_model: value } });
        A.applySettingsPayload(res);
        A.toast(`Модель для Claude Code: ${value}`, "success", 2800);
        if (isCurrent(seq, "claude")) {
          const status = S.claude.status || {};
          if (status.gateway && S.status) status.gateway = S.status.claude_gateway;
          view.innerHTML = claudeHtml(status);
          bindClaudeEvents(seq);
        }
      } catch (err) {
        A.toast(A.errorMessage(err), "error");
        if (isCurrent(seq, "claude")) {
          view.innerHTML = claudeHtml(S.claude.status || {});
          bindClaudeEvents(seq);
        }
      }
    });

    const launchBtn = document.getElementById("claude-launch-btn");
    if (launchBtn) launchBtn.addEventListener("click", async () => {
      const projectId = (document.getElementById("claude-project-select") || {}).value || S.claude.selectedProjectId;
      if (!projectId || launchBtn.disabled) return;
      launchBtn.disabled = true;
      const original = launchBtn.innerHTML;
      launchBtn.innerHTML = '<span class="spinner" style="width:16px;height:16px;border-top-color:#fff"></span>Запускаю…';
      try {
        const res = await A.api("/api/claude/launch", { method: "POST", body: { project_id: projectId } });
        try { localStorage.setItem("aiws_claude_launched", "1"); } catch (_e) { /* ignore */ }
        A.toast(`Claude Code запущен в проекте «${res.project_name || ""}». Открыто отдельное окно консоли.`, "success", 5200);
      } catch (err) {
        A.toast(A.errorMessage(err), "error", 6500);
      } finally {
        launchBtn.disabled = false;
        launchBtn.innerHTML = original;
      }
    });

    const writeBtn = document.getElementById("claude-write-settings-btn");
    if (writeBtn) writeBtn.addEventListener("click", async () => {
      const projectId = (document.getElementById("claude-project-select") || {}).value || S.claude.selectedProjectId;
      if (!projectId || writeBtn.disabled) return;
      const project = (S.projects || []).find((p) => p.id === projectId);
      const ok = await A.confirmModal({
        title: "Записать настройки в проект?",
        icon: "save",
        iconClass: "warn",
        html: `<p>В проекте <strong>«${A.esc(project ? project.name : "выбранный проект")}»</strong> будет создан файл <code>.claude/settings.local.json</code> с переменными окружения Claude Code.</p>
          <div class="callout warn mt-12">${A.icon("alert-triangle")}<div>Токен моста (или ключ шлюза) сохранится в файле в открытом виде. Не публикуйте этот файл и не добавляйте его в систему контроля версий.</div></div>`,
        confirmText: "Записать файл",
        cancelText: "Отмена",
      });
      if (!ok) return;
      writeBtn.disabled = true;
      const original = writeBtn.innerHTML;
      writeBtn.innerHTML = '<span class="spinner" style="width:15px;height:15px"></span>Записываю…';
      try {
        const res = await A.api("/api/claude/write-settings", { method: "POST", body: { project_id: projectId } });
        A.toast(`Настройки записаны в ${res.path}. Теперь Claude Code можно запускать в терминале из папки проекта.`, "success", 6000);
      } catch (err) {
        A.toast(A.errorMessage(err), "error", 6000);
      } finally {
        writeBtn.disabled = false;
        writeBtn.innerHTML = original;
      }
    });

    view.querySelectorAll("[data-copy-cmd]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const box = btn.closest(".cmd-box");
        const code = box ? box.querySelector("code") : null;
        const ok = await A.copyText(code ? code.textContent : "");
        if (!ok) { A.toast("Не удалось скопировать команду.", "error"); return; }
        const original = btn.innerHTML;
        btn.innerHTML = A.icon("check");
        setTimeout(() => { if (btn.isConnected) btn.innerHTML = original; }, 1500);
      });
    });
  }

  // -----------------------------------------------------------------------
  // Баланс и пополнение (Vopros API)
  // -----------------------------------------------------------------------
  const PAYMENT_STATUS = {
    pending: { label: "Ожидает оплаты", cls: "amber" },
    review: { label: "Тестовый режим (review)", cls: "violet" },
    paid: { label: "Оплачен", cls: "green" },
    succeeded: { label: "Оплачен", cls: "green" },
    failed: { label: "Ошибка оплаты", cls: "red" },
    canceled: { label: "Отменён", cls: "red" },
    cancelled: { label: "Отменён", cls: "red" },
  };
  const TOPUP_TRACKER_KEY = "aiws_topup_tracker";
  const TOPUP_POLL_MS = 2500;
  const TOPUP_WATCH_LIMIT_MS = 15 * 60 * 1000;
  const TOPUP_RETURN_LIMIT_MS = 2 * 60 * 60 * 1000;
  let topupWatchToken = 0;
  let topupWatchTimer = null;

  function parseHashQuery() {
    const raw = String(location.hash || "");
    const idx = raw.indexOf("?");
    const out = {};
    if (idx < 0) return out;
    for (const part of raw.slice(idx + 1).split("&")) {
      if (!part) continue;
      const eq = part.indexOf("=");
      const k = eq >= 0 ? part.slice(0, eq) : part;
      const v = eq >= 0 ? part.slice(eq + 1) : "";
      try { out[decodeURIComponent(k)] = decodeURIComponent(v.replace(/\+/g, " ")); } catch (_e) { out[k] = v; }
    }
    return out;
  }
  function paymentStatusMeta(status) {
    return PAYMENT_STATUS[String(status || "").toLowerCase()] || { label: status || "—", cls: "" };
  }
  function safeExternalUrl(url) {
    const s = String(url || "");
    return /^https?:\/\//i.test(s) ? s : "";
  }
  function balanceSupported() {
    const st = S.status || {};
    return st.provider === "vopros" && st.configured;
  }

  function balanceUnavailableHtml() {
    const st = S.status || {};
    let title = "Управление балансом доступно в режиме Vopros API";
    let text = `Сейчас выбран режим «${st.provider_label || "—"}». Чтобы видеть остаток и пополнять его через СБП, переключитесь на Vopros API и укажите API-ключ.`;
    if (st.provider === "vopros" && !st.configured) {
      title = "Сначала укажите API-ключ Vopros API";
      text = "Баланс и пополнение работают по вашему ключу sk-api-…. Добавьте ключ в настройках — после этого здесь появится остаток и возможность пополнить счёт через СБП.";
    }
    return `<div class="page-narrow"><div class="card card-pad"><div class="empty-block balance-unavailable">
      <div class="empty-icon">${A.icon("wallet")}</div>
      <div class="empty-title">${A.esc(title)}</div>
      <p>${A.esc(text)}</p>
      <a class="btn btn-primary" href="#/settings">${A.icon("key")}Открыть настройки</a>
    </div></div></div>`;
  }

  function balanceAmountPreviewText() {
    const raw = String(S.balance.amount || "").trim().replace(/\u00a0/g, "").replace(/\s+/g, "").replace(",", ".");
    const amount = Number(raw);
    const fx = S.balance.data && S.balance.data.fx_rate ? Number(S.balance.data.fx_rate) : NaN;
    if (!Number.isFinite(amount) || amount <= 0) return "Введите сумму в рублях — покажем, сколько примерно зачислится в долларах.";
    if (!Number.isFinite(fx) || fx <= 0) return "Курс ЦБ и точная сумма в долларах будут зафиксированы в счёте при его создании.";
    return `По текущему курсу ${A.fmtRate(fx)} это примерно ${A.fmtUsd(amount / fx)}. Точный курс и сумма фиксируются в счёте.`;
  }

  // --- Ожидание оплаты: возврат из Platega, опрос баланса и popup-окно ---
  function clearSavedTopupTracker() {
    try { localStorage.removeItem(TOPUP_TRACKER_KEY); } catch (_e) { /* ignore */ }
  }

  function saveTopupTracker() {
    const tr = S.balance.tracker;
    if (!tr || tr.phase !== "waiting") { clearSavedTopupTracker(); return; }
    try {
      localStorage.setItem(TOPUP_TRACKER_KEY, JSON.stringify({
        phase: "waiting",
        paymentId: tr.paymentId || "",
        amountRub: Number(tr.amountRub) || 0,
        amountUsd: Number(tr.amountUsd) || 0,
        usdMicro: Number(tr.usdMicro) || 0,
        baselineMicro: (tr.baselineMicro === null || tr.baselineMicro === undefined) ? null : Number(tr.baselineMicro),
        viaReturn: !!tr.viaReturn,
        startedAt: tr.startedAt || Date.now(),
      }));
    } catch (_e) { /* ignore */ }
  }

  function loadSavedTopupTracker() {
    try {
      const raw = localStorage.getItem(TOPUP_TRACKER_KEY);
      if (!raw) return null;
      const obj = JSON.parse(raw);
      if (!obj || obj.phase !== "waiting") return null;
      const startedAt = Number(obj.startedAt) || 0;
      if (!startedAt || Date.now() - startedAt > TOPUP_RETURN_LIMIT_MS) {
        clearSavedTopupTracker();
        return null;
      }
      return {
        phase: "waiting",
        paymentId: String(obj.paymentId || ""),
        amountRub: Number(obj.amountRub) || 0,
        amountUsd: Number(obj.amountUsd) || 0,
        usdMicro: Number(obj.usdMicro) || 0,
        baselineMicro: (obj.baselineMicro === null || obj.baselineMicro === undefined) ? null : Number(obj.baselineMicro),
        successMicro: null,
        viaReturn: !!obj.viaReturn,
        startedAt: startedAt,
        finishedAt: null,
        message: "",
      };
    } catch (_e) {
      return null;
    }
  }

  function ensureTrackerLoaded() {
    const b = S.balance;
    if (b.tracker) return b.tracker;
    const saved = loadSavedTopupTracker();
    if (saved) b.tracker = saved;
    return b.tracker;
  }

  function trackedPayment(tr) {
    if (!tr) return null;
    const list = (S.balance.payments || []).slice();
    if (S.balance.topupResult) list.unshift(S.balance.topupResult);
    for (const p of list) {
      if (p && tr.paymentId && String(p.id) === String(tr.paymentId)) return p;
    }
    return null;
  }

  function enrichTrackerFromPayments() {
    const tr = S.balance.tracker;
    if (!tr) return;
    const pay = trackedPayment(tr);
    if (!pay) return;
    if (pay.amount_rub !== undefined) tr.amountRub = Number(pay.amount_rub) || tr.amountRub || 0;
    if (pay.amount_usd !== undefined) tr.amountUsd = Number(pay.amount_usd) || tr.amountUsd || 0;
    if (pay.usd_micro !== undefined) tr.usdMicro = Number(pay.usd_micro) || tr.usdMicro || 0;
    if (!tr.paymentId && pay.id) tr.paymentId = String(pay.id);
  }

  function effectivePaymentStatus(payment) {
    const tr = S.balance.tracker;
    if (tr && payment && tr.paymentId && String(tr.paymentId) === String(payment.id)) {
      if (tr.phase === "success") return "paid";
      if (tr.phase === "failed") return "failed";
    }
    return String((payment && payment.status) || "pending").toLowerCase();
  }

  function trackerIsWaiting() {
    const tr = S.balance.tracker;
    return !!(tr && tr.phase === "waiting");
  }

  function topupNoticeHtml() {
    const tr = S.balance.tracker;
    if (!tr) return "";
    const amountText = tr.amountUsd ? ` на ${A.fmtUsd(tr.amountUsd)}` : (tr.amountRub ? ` (счёт на ${A.fmtRub(tr.amountRub)})` : "");
    if (tr.phase === "success") {
      const bal = S.balance.data ? A.fmtBalanceUsd(S.balance.data.balance_usd) : null;
      return `<div class="callout success mt-12 topup-notice" id="topup-notice" role="status">${A.icon("check")}<div><strong>Оплата получена.</strong> Баланс пополнен${A.esc(amountText)}${bal ? `, текущий баланс: <strong>${A.esc(bal)}</strong>` : ""}.<div class="mt-8"><a class="btn btn-primary btn-sm" href="#/chat">${A.icon("chat")}Начать занятие</a> <button type="button" class="btn btn-secondary btn-sm" data-balance-action="dismiss-notice">${A.icon("check")}Скрыть</button></div></div></div>`;
    }
    if (tr.phase === "failed") {
      return `<div class="callout warn mt-12 topup-notice" id="topup-notice" role="alert">${A.icon("alert-triangle")}<div><strong>Оплата не завершена.</strong> Счёт${A.esc(amountText)} отменён или платёж не прошёл. Деньги не списаны — можно создать новый счёт и попробовать снова.</div></div>`;
    }
    if (tr.phase === "waiting") {
      return `<div class="callout mt-12 topup-notice topup-waiting" id="topup-notice" role="status">${A.icon("clock")}<div><div class="topup-waiting-line"><span class="spinner spinner-sm"></span><strong>Ожидаем подтверждение оплаты${A.esc(tr.amountRub ? " (" + A.fmtRub(tr.amountRub) + ")" : "")}…</strong></div><div class="small muted">Баланс обновится автоматически через несколько секунд после зачисления. Страницу можно не обновлять.</div><div class="mt-8"><button type="button" class="btn btn-secondary btn-sm" data-balance-action="refresh">${A.icon("refresh")}Проверить зачисление</button> <button type="button" class="btn btn-ghost btn-sm" data-balance-action="stop-wait">Остановить ожидание</button></div></div></div>`;
    }
    if (tr.phase === "timeout") {
      return `<div class="callout warn mt-12 topup-notice" id="topup-notice">${A.icon("alert-triangle")}<div><strong>Зачисление пока не пришло.</strong> ${A.esc(tr.message || "Если вы уже оплатили счёт, нажмите «Проверить зачисление» через минуту.")}<div class="mt-8"><button type="button" class="btn btn-secondary btn-sm" data-balance-action="refresh">${A.icon("refresh")}Проверить зачисление</button></div></div></div>`;
    }
    return "";
  }

  function paymentResultHtml(payment) {
    if (!payment) return "";
    const meta = paymentStatusMeta(effectivePaymentStatus(payment));
    const url = safeExternalUrl(payment.payment_url);
    const tr = S.balance.tracker;
    const isWaiting = !!(tr && tr.phase === "waiting" && tr.paymentId && String(tr.paymentId) === String(payment.id));
    let statusNote;
    if (meta.cls === "green") statusNote = "Оплата получена, баланс пополнен.";
    else if (meta.cls === "red") statusNote = "Оплата не завершена. Создайте новый счёт, чтобы попробовать снова.";
    else if (payment.status === "review") statusNote = "Шлюз вернул статус review — это тестовый режим без реальной оплаты. Проверьте баланс после завершения.";
    else statusNote = "Счёт создан и ждёт оплаты. После оплаты вы автоматически вернётесь в рабочее место, а баланс обновится сам.";
    return `<div class="payment-result" id="payment-result">
      <div class="payment-result-head">
        <div class="payment-result-icon">${A.icon("check")}</div>
        <div class="grow"><div class="payment-result-title">Счёт на пополнение создан</div><div class="small muted">${A.esc(statusNote)}</div></div>
        <span class="badge ${meta.cls}">${A.esc(meta.label)}</span>
      </div>
      <div class="payment-result-values">
        <div class="pay-val"><div class="pay-val-label">К оплате</div><div class="pay-val-num">${A.esc(A.fmtRub(payment.amount_rub))}</div></div>
        <div class="pay-val-arrow">${A.icon("arrow-right")}</div>
        <div class="pay-val"><div class="pay-val-label">Будет зачислено</div><div class="pay-val-num accent">${A.esc(A.fmtUsd(payment.amount_usd))}</div></div>
        <div class="pay-val"><div class="pay-val-label">Курс ЦБ в счёте</div><div class="pay-val-num small-num">${A.esc(A.fmtRate(payment.fx_rate))}</div></div>
      </div>
      <div class="payment-result-actions">
        ${url ? `<a class="btn btn-primary" href="${A.escAttr(url)}" target="_blank" rel="noopener noreferrer" data-balance-action="pay" data-pay-url="${A.escAttr(url)}">${A.icon("external")}Перейти к оплате</a>` : '<span class="badge amber">Ссылка на оплату не получена</span>'}
        ${url ? `<button type="button" class="btn btn-secondary" data-balance-action="copy-pay-url">${A.icon("copy")}Скопировать ссылку</button>` : ""}
        <button type="button" class="btn btn-secondary" data-balance-action="refresh">${A.icon("refresh")}Проверить зачисление</button>
      </div>
      ${isWaiting ? `<div class="payment-wait" id="payment-wait"><span class="spinner spinner-sm"></span><span>Ожидаем оплату. Можно оплатить в отдельном окне — после подтверждения баланс обновится автоматически.</span></div>` : ""}
      <div class="payment-result-meta small muted">ID счёта: <span class="mono">${A.esc(payment.id || "—")}</span>${payment.provider_tx_id ? ` · транзакция: <span class="mono">${A.esc(payment.provider_tx_id)}</span>` : ""}</div>
    </div>`;
  }

  function paymentsListHtml() {
    const list = S.balance.payments || [];
    if (!list.length) {
      return `<div class="empty-block" style="padding:22px 12px"><div class="empty-icon">${A.icon("wallet")}</div><div class="empty-title">Счетов пока нет</div><p>Созданные счета на пополнение появятся здесь и сохранятся на этом компьютере.</p></div>`;
    }
    return `<div class="payments-list">${list.map((p) => {
      const meta = paymentStatusMeta(effectivePaymentStatus(p));
      const url = safeExternalUrl(p.payment_url);
      return `<div class="payment-item">
        <div class="payment-item-icon">${A.icon("wallet")}</div>
        <div class="grow">
          <div class="payment-item-title">${A.esc(A.fmtRub(p.amount_rub))} <span class="pay-arrow">→</span> ${A.esc(A.fmtUsd(p.amount_usd))}</div>
          <div class="payment-item-sub"><span class="badge ${meta.cls}">${A.esc(meta.label)}</span><span>${A.esc(A.formatDateTime(p.saved_at || p.created_at))}</span>${p.fx_rate ? `<span>курс ${A.esc(A.fmtRate(p.fx_rate))}</span>` : ""}</div>
        </div>
        ${url ? `<a class="btn btn-secondary btn-sm" href="${A.escAttr(url)}" target="_blank" rel="noopener noreferrer">${A.icon("external")}Открыть</a>` : ""}
      </div>`;
    }).join("")}</div>`;
  }

  function balanceContentHtml() {
    const b = S.balance;
    const d = b.data;
    const loading = b.loading && !d;
    const amountRaw = String(b.amount || "");
    const chips = [300, 500, 1000, 2000, 5000];
    const negative = !!(d && Number(d.balance_usd) <= 0);
    const low = !!(d && !negative && Number(d.balance_usd) < 0.2);
    const updatedText = b.fetchedAt ? `Обновлено: ${A.formatDateTime(b.fetchedAt)}` : "Данные ещё не загружались";
    let balanceValue;
    if (d) balanceValue = A.fmtBalanceUsd(d.balance_usd);
    else if (loading) balanceValue = "Загрузка…";
    else balanceValue = "—";
    let valueClass = "balance-value";
    if (negative) valueClass += " negative";
    const rubText = d && d.balance_rub_estimate !== null && d.balance_rub_estimate !== undefined ? `≈ ${A.fmtRub(d.balance_rub_estimate)}` : "";
    const fxText = d && d.fx_rate ? `Курс ЦБ: ${A.fmtRate(d.fx_rate)}` : (d ? "Курс ЦБ сейчас недоступен" : "");
    const account = d ? [d.username ? "@" + d.username : "", d.user_id !== null && d.user_id !== undefined ? "ID " + d.user_id : ""].filter(Boolean).join(" · ") : "";
    let alertHtml = "";
    if (negative) {
      alertHtml = `<div class="callout danger mt-12">${A.icon("alert-triangle")}<div><strong>Баланс исчерпан${Number(d.balance_usd) < 0 ? " и ушёл в минус" : ""}.</strong> Запросы к моделям и генерация изображений будут отвечать ошибкой 402, пока вы не пополните баланс. Создайте счёт ниже и оплатите его через СБП.</div></div>`;
    } else if (low) {
      alertHtml = `<div class="callout warn mt-12">${A.icon("alert-triangle")}<div><strong>Баланс почти исчерпан.</strong> Его может не хватить на резерв следующего запроса. Рекомендуем пополнить баланс заранее.</div></div>`;
    }
    let errorHtml = "";
    if (b.error) {
      errorHtml = `<div class="callout danger mt-12">${A.icon("alert-circle")}<div><strong>Не удалось обновить баланс.</strong><br>${A.esc(b.error)}<div class="mt-8"><button type="button" class="btn btn-secondary btn-sm" data-balance-action="refresh">${A.icon("refresh")}Повторить</button></div></div></div>`;
    }
    const topupDisabled = b.topupBusy ? " disabled" : "";
    const refreshDisabled = b.loading ? " disabled" : "";
    return `<div class="balance-grid">
      <div class="balance-col">
        <div class="card balance-card">
          <div class="balance-card-head">
            <div class="balance-label">${A.icon("wallet")}Баланс Vopros API</div>
            ${account ? `<span class="badge accent">${A.esc(account)}</span>` : ""}
          </div>
          <div class="${valueClass}" id="balance-value">${A.esc(balanceValue)}</div>
          <div class="balance-sub">
            ${rubText ? `<span class="balance-rub">${A.esc(rubText)}</span>` : ""}${rubText && fxText ? '<span class="meta-sep"></span>' : ""}${fxText ? `<span>${A.esc(fxText)}</span>` : ""}
          </div>
          <div class="balance-footer">
            <span class="small muted">${A.esc(updatedText)}${d && d.balance_micro_usd !== undefined && d.balance_micro_usd !== null ? ` · ${A.fmtNum(d.balance_micro_usd)} micro-USD` : ""}</span>
            <div class="balance-actions">
              <button type="button" class="btn btn-secondary btn-sm" data-balance-action="refresh"${refreshDisabled}>${b.loading ? '<span class="spinner" style="width:14px;height:14px"></span>Обновляю…' : `${A.icon("refresh")}Обновить баланс`}</button>
              <a class="btn btn-ghost btn-sm" href="https://api.vopros-ii.ru/billing" target="_blank" rel="noopener noreferrer">${A.icon("external")}Кабинет Vopros API</a>
            </div>
          </div>
          ${alertHtml}${errorHtml}
        </div>
        ${topupNoticeHtml()}

        <div class="card card-pad" id="topup-card">
          <div class="section-head">
            <div><div class="section-title">${A.icon("plus")}Пополнить баланс</div><div class="section-sub">Оплата через СБП (Platega) · от 300 до 10 000 ₽</div></div>
          </div>
          <div class="topup-chips" role="group" aria-label="Быстрый выбор суммы">
            ${chips.map((v) => `<button type="button" class="topup-chip${String(v) === amountRaw.trim() ? " selected" : ""}" data-amount="${v}">${A.fmtNum(v)} ₽</button>`).join("")}
          </div>
          <div class="field">
            <label class="label" for="topup-amount">Сумма пополнения, ₽</label>
            <div class="amount-input-wrap">
              <input class="input amount-input" id="topup-amount" type="text" inputmode="decimal" value="${A.escAttr(amountRaw)}" placeholder="1000" autocomplete="off" aria-describedby="topup-preview">
              <span class="amount-suffix">₽</span>
            </div>
            <div class="hint" id="topup-preview">${A.esc(balanceAmountPreviewText())}</div>
          </div>
          <div class="modal-error" id="topup-error">${A.esc(b.topupError || "")}</div>
          <div class="form-actions mt-12">
            <button type="button" class="btn btn-primary btn-lg" id="topup-submit"${topupDisabled}>${b.topupBusy ? '<span class="spinner" style="width:16px;height:16px;border-top-color:#fff"></span>Создаю счёт…' : `${A.icon("wallet")}Создать счёт на оплату`}</button>
            <span class="small muted">Создание счёта не списывает деньги и не меняет баланс. После оплаты вы вернётесь в рабочее место автоматически.</span>
          </div>
          ${paymentResultHtml(b.topupResult)}
        </div>
      </div>
      <div class="balance-col">
        <div class="card card-pad">
          <div class="section-head"><div><div class="section-title">${A.icon("book")}Как пополнить</div></div></div>
          <div class="steps">
            <div class="step"><div class="step-num">1</div><div><div class="step-title">Создайте счёт</div><div class="step-text">Укажите сумму от 300 до 10 000 ₽. Курс ЦБ фиксируется в момент создания счёта, а зачисление на баланс происходит в долларах после подтверждения оплаты.</div></div></div>
            <div class="step"><div class="step-num">2</div><div><div class="step-title">Оплатите через СБП</div><div class="step-text">Нажмите «Перейти к оплате» — откроется отдельное окно Platega. После оплаты браузер автоматически вернётся в рабочее место, а окно оплаты закроется. Неоплаченный счёт можно игнорировать.</div></div></div>
            <div class="step"><div class="step-num">3</div><div><div class="step-title">Дождитесь зачисления</div><div class="step-text">Баланс обновится сам в течение нескольких секунд после подтверждения платежа: страница опрашивает шлюз каждые 2–3 секунды. Статус ожидания и итог появятся над формой пополнения.</div></div></div>
          </div>
          <div class="callout mt-12">${A.icon("shield")}<div>Запросы работают по вашему ключу <code>sk-api-…</code>. API баланса не кеширует ответы, поэтому остаток всегда актуален. Лимит создания счетов — до 30 за 5 минут. Баланс зачисляется только после подтверждения платежа Platega.</div></div>
        </div>
        <div class="card card-pad">
          <div class="section-head"><div><div class="section-title">${A.icon("clock")}История счетов</div><div class="section-sub">Хранится локально на этом компьютере</div></div></div>
          ${paymentsListHtml()}
        </div>
      </div>
    </div>`;
  }

  function updateBalanceAmountUi() {
    const b = S.balance;
    const input = document.getElementById("topup-amount");
    const preview = document.getElementById("topup-preview");
    if (preview) preview.textContent = balanceAmountPreviewText();
    A.$$(".topup-chip").forEach((chip) => chip.classList.toggle("selected", chip.dataset.amount === String(b.amount || "").trim()));
    if (input && input.value !== String(b.amount || "")) input.value = String(b.amount || "");
  }

  function parseTopupAmountClient(raw) {
    const s = String(raw == null ? "" : raw).trim().replace(/\u00a0/g, "").replace(/\s+/g, "").replace(",", ".");
    if (!s) return { error: "Укажите сумму пополнения в рублях." };
    if (!/^\d+(\.\d{1,2})?$/.test(s)) {
      if (/^\d+\.\d{3,}$/.test(s)) return { error: "Сумму можно указать с точностью до копеек (не более двух знаков после запятой)." };
      return { error: "Сумма должна быть числом, например 1000 или 1000.50." };
    }
    const n = Number(s);
    if (!Number.isFinite(n)) return { error: "Некорректная сумма." };
    if (n < 300 || n > 10000) return { error: "Сумма пополнения должна быть от 300 до 10 000 ₽." };
    return { value: n };
  }

  function renderBalanceContent(seq) {
    const page = document.getElementById("balance-page");
    if (!page) return;
    page.innerHTML = balanceContentHtml();
  }

  function applyBalanceData(data, fetchedAt, payments) {
    const b = S.balance;
    if (data) {
      b.data = data;
      b.fetchedAt = fetchedAt || b.fetchedAt;
      b.error = null;
      b.errorCode = "";
      b.initialized = true;
      if (S.stats) {
        S.stats.last_balance_usd = data.balance_usd;
        S.stats.balance_checked_at = b.fetchedAt;
      }
    }
    if (payments) b.payments = payments;
  }

  function openPaymentWindow(url) {
    const u = safeExternalUrl(url);
    if (!u) { A.toast("Ссылка на оплату недоступна.", "warning"); return; }
    let win = null;
    try { win = window.open(u, "aiws_pay", "popup=yes,width=520,height=760,resizable=yes,scrollbars=yes"); } catch (_e) { win = null; }
    if (!win) {
      try { win = window.open(u, "_blank"); } catch (_e2) { win = null; }
    }
    if (win) {
      S.balance.payWindow = win;
      try { win.focus(); } catch (_e3) { /* ignore */ }
      return;
    }
    A.toast("Окно оплаты не открылось — открываю страницу оплаты в этой вкладке. После оплаты вы автоматически вернётесь в рабочее место.", "warning", 5600);
    location.href = u;
  }

  function closePayPopup() {
    const win = S.balance.payWindow;
    S.balance.payWindow = null;
    if (!win) return;
    try { if (!win.closed) win.close(); } catch (_e) { /* ignore */ }
  }

  function cancelTopupWatch() {
    topupWatchToken += 1;
    if (topupWatchTimer) { clearTimeout(topupWatchTimer); topupWatchTimer = null; }
  }

  function clearBalanceReturnQuery() {
    if (S.route.name !== "balance") return;
    if (String(location.hash || "").indexOf("?") !== -1) history.replaceState(null, "", "#/balance");
  }

  function finishTopupSuccess(data, fetchedAt, payments) {
    const b = S.balance;
    const tr = b.tracker;
    if (!tr) return;
    tr.phase = "success";
    tr.finishedAt = Date.now();
    tr.message = "";
    if (data && data.balance_micro_usd !== undefined) tr.successMicro = Number(data.balance_micro_usd);
    clearSavedTopupTracker();
    cancelTopupWatch();
    closePayPopup();
    applyBalanceData(data, fetchedAt, payments);
    clearBalanceReturnQuery();
    if (isCurrent(S.routeSeq, "balance")) renderBalanceContent(S.routeSeq);
    A.toast("Оплата получена — баланс пополнен.", "success", 6000);
    try { window.focus(); } catch (_e) { /* ignore */ }
  }

  function finishTopupFailed(message, paymentId) {
    const b = S.balance;
    let tr = b.tracker;
    const same = !!(tr && (!paymentId || !tr.paymentId || String(tr.paymentId) === String(paymentId)));
    if (same) {
      tr.phase = "failed";
      tr.finishedAt = Date.now();
      tr.message = message || "";
      if (!tr.paymentId && paymentId) tr.paymentId = String(paymentId);
    } else {
      b.tracker = {
        phase: "failed", paymentId: String(paymentId || ""), amountRub: 0, amountUsd: 0, usdMicro: 0,
        baselineMicro: null, successMicro: null, viaReturn: true, startedAt: Date.now(), finishedAt: Date.now(), message: message || "",
      };
    }
    clearSavedTopupTracker();
    cancelTopupWatch();
    closePayPopup();
    clearBalanceReturnQuery();
    b.topupResult = null;
    if (isCurrent(S.routeSeq, "balance")) renderBalanceContent(S.routeSeq);
  }

  function finishTopupTimeout() {
    const b = S.balance;
    const tr = b.tracker;
    if (!tr || tr.phase !== "waiting") return;
    tr.phase = "timeout";
    tr.finishedAt = Date.now();
    tr.message = "Если вы уже оплатили счёт, нажмите «Проверить зачисление» — баланс подтянется после подтверждения платежа.";
    clearSavedTopupTracker();
    cancelTopupWatch();
    if (isCurrent(S.routeSeq, "balance")) renderBalanceContent(S.routeSeq);
  }

  function checkTrackerAfterBalance(data, fetchedAt, payments) {
    const b = S.balance;
    const tr = b.tracker;
    if (!tr || tr.phase !== "waiting" || !data) return false;
    enrichTrackerFromPayments();
    const micro = Number(data.balance_micro_usd);
    if (!Number.isFinite(micro)) return false;
    if (tr.baselineMicro === null || tr.baselineMicro === undefined) {
      if (tr.viaReturn) {
        finishTopupSuccess(data, fetchedAt, payments);
        return true;
      }
      tr.baselineMicro = micro;
      saveTopupTracker();
      return false;
    }
    if (micro > Number(tr.baselineMicro)) {
      finishTopupSuccess(data, fetchedAt, payments);
      return true;
    }
    return false;
  }

  function scheduleTopupPoll(token, delay) {
    if (topupWatchTimer) clearTimeout(topupWatchTimer);
    topupWatchTimer = setTimeout(() => { topupWatchTimer = null; pollTopup(token); }, delay);
  }

  async function pollTopup(token) {
    if (token !== topupWatchToken) return;
    const tr = S.balance.tracker;
    if (!tr || tr.phase !== "waiting") return;
    if (!balanceSupported()) return;
    if (Date.now() - (tr.startedAt || Date.now()) > TOPUP_WATCH_LIMIT_MS) {
      finishTopupTimeout();
      return;
    }
    try {
      const res = await A.api("/api/balance");
      if (token !== topupWatchToken) return;
      const cur = S.balance.tracker;
      if (!cur || cur.phase !== "waiting") return;
      const data = res && res.balance ? res.balance : null;
      if (data) {
        const prev = S.balance.data;
        applyBalanceData(data, res.fetched_at, res.payments);
        if (checkTrackerAfterBalance(data, res.fetched_at, res.payments)) return;
        if (isCurrent(S.routeSeq, "balance") && (!prev || String(prev.balance_usd) !== String(data.balance_usd))) {
          renderBalanceContent(S.routeSeq);
        }
      }
    } catch (_err) {
      // Временная сетевая ошибка не должна сбрасывать ожидание оплаты.
    }
    if (token !== topupWatchToken) return;
    const after = S.balance.tracker;
    if (after && after.phase === "waiting") scheduleTopupPoll(token, TOPUP_POLL_MS);
  }

  function startTopupWatch(initialDelay) {
    cancelTopupWatch();
    const token = topupWatchToken;
    const b = S.balance;
    if (!b.tracker || b.tracker.phase !== "waiting") return;
    scheduleTopupPoll(token, initialDelay === undefined ? TOPUP_POLL_MS : initialDelay);
  }

  function bindBalanceEvents(seq) {
    const page = document.getElementById("balance-page");
    if (!page) return;
    page.addEventListener("click", (e) => {
      const chip = e.target.closest(".topup-chip");
      if (chip) {
        S.balance.amount = chip.dataset.amount;
        S.balance.topupError = "";
        const err = document.getElementById("topup-error");
        if (err) err.textContent = "";
        updateBalanceAmountUi();
        return;
      }
      if (e.target.closest("#topup-submit")) {
        submitTopup(seq);
        return;
      }
      const payEl = e.target.closest('[data-balance-action="pay"]');
      if (payEl) {
        if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button === 1) return;
        e.preventDefault();
        openPaymentWindow(payEl.dataset.payUrl || payEl.getAttribute("href") || "");
        return;
      }
      const actionEl = e.target.closest("[data-balance-action]");
      if (!actionEl) return;
      const action = actionEl.dataset.balanceAction;
      if (action === "refresh") {
        refreshBalance(seq, { notify: true });
      } else if (action === "copy-pay-url") {
        const payment = S.balance.topupResult;
        const url = payment ? safeExternalUrl(payment.payment_url) : "";
        if (!url) { A.toast("Ссылка на оплату недоступна.", "warning"); return; }
        A.copyText(url).then((ok) => A.toast(ok ? "Ссылка на оплату скопирована." : "Не удалось скопировать ссылку.", ok ? "success" : "error", 2800));
      } else if (action === "dismiss-notice") {
        S.balance.tracker = null;
        renderBalanceContent(seq);
      } else if (action === "stop-wait") {
        cancelTopupWatch();
        clearSavedTopupTracker();
        S.balance.tracker = null;
        S.balance.payWindow = null;
        clearBalanceReturnQuery();
        if (isCurrent(seq, "balance")) renderBalanceContent(seq);
        A.toast("Ожидание оплаты остановлено. Проверить зачисление можно кнопкой «Обновить баланс».", "info", 4200);
      }
    });
    page.addEventListener("input", (e) => {
      if (e.target && e.target.id === "topup-amount") {
        S.balance.amount = e.target.value;
        S.balance.topupError = "";
        const err = document.getElementById("topup-error");
        if (err) err.textContent = "";
        A.$$(".topup-chip").forEach((chip) => chip.classList.toggle("selected", chip.dataset.amount === String(S.balance.amount || "").trim()));
        const preview = document.getElementById("topup-preview");
        if (preview) preview.textContent = balanceAmountPreviewText();
      }
    });
    page.addEventListener("keydown", (e) => {
      if (e.target && e.target.id === "topup-amount" && e.key === "Enter") {
        e.preventDefault();
        submitTopup(seq);
      }
    });
  }

  async function refreshBalance(seq, opts = {}) {
    const b = S.balance;
    if (b.loading) return;
    const wasWaiting = trackerIsWaiting();
    b.loading = true;
    renderBalanceContent(seq);
    try {
      const res = await A.api("/api/balance");
      const data = res.balance || b.data;
      applyBalanceData(data, res.fetched_at, res.payments);
      b.error = null;
      b.errorCode = "";
      b.initialized = true;
      enrichTrackerFromPayments();
      b.loading = false;
      const finished = wasWaiting ? checkTrackerAfterBalance(b.data, b.fetchedAt, b.payments) : false;
      if (!finished) {
        if (isCurrent(seq, "balance")) renderBalanceContent(seq);
        if (opts.notify) A.toast(b.data ? `Баланс обновлён: ${A.fmtBalanceUsd(b.data.balance_usd)}` : "Баланс обновлён.", "success", 3200);
        if (trackerIsWaiting() && !topupWatchTimer) startTopupWatch(TOPUP_POLL_MS);
      }
    } catch (err) {
      b.loading = false;
      b.error = A.errorMessage(err);
      b.errorCode = (err && err.code) || "";
      if (isCurrent(seq, "balance")) renderBalanceContent(seq);
      if (opts.notify) A.toast(A.errorMessage(err), "error", 5200);
    }
  }

  async function submitTopup(seq) {
    const b = S.balance;
    if (b.topupBusy) return;
    const parsed = parseTopupAmountClient(b.amount);
    if (parsed.error) {
      b.topupError = parsed.error;
      const err = document.getElementById("topup-error");
      if (err) err.textContent = parsed.error;
      const input = document.getElementById("topup-amount");
      if (input) input.focus();
      return;
    }
    const baselineMicro = b.data && b.data.balance_micro_usd !== undefined && b.data.balance_micro_usd !== null
      ? Number(b.data.balance_micro_usd)
      : null;
    b.topupError = "";
    b.topupBusy = true;
    if (isCurrent(seq, "balance")) renderBalanceContent(seq);
    try {
      const res = await A.api("/api/balance/topup", { method: "POST", body: { amount_rub: parsed.value } });
      b.topupBusy = false;
      const pay = res.payment || null;
      b.topupResult = pay;
      if (res.payments) b.payments = res.payments;
      if (pay) {
        const usdMicro = Number(pay.usd_micro) || Math.round((Number(pay.amount_usd) || 0) * 1000000) || 0;
        b.tracker = {
          phase: "waiting",
          paymentId: String(pay.id || ""),
          amountRub: Number(pay.amount_rub) || parsed.value,
          amountUsd: Number(pay.amount_usd) || 0,
          usdMicro: usdMicro,
          baselineMicro: (baselineMicro !== null && Number.isFinite(baselineMicro)) ? baselineMicro : null,
          successMicro: null,
          viaReturn: false,
          startedAt: Date.now(),
          finishedAt: null,
          message: "",
        };
        saveTopupTracker();
        startTopupWatch(TOPUP_POLL_MS);
      }
      if (isCurrent(seq, "balance")) {
        renderBalanceContent(seq);
        const resultEl = document.getElementById("payment-result");
        if (resultEl) resultEl.scrollIntoView({ block: "nearest", behavior: "smooth" });
      }
      A.toast(
        pay
          ? `Счёт на ${A.fmtRub(pay.amount_rub || parsed.value)} создан. Оплатите его через СБП — после оплаты вы автоматически вернётесь в рабочее место.`
          : "Счёт создан. Оплатите его через СБП.",
        "success",
        5600
      );
    } catch (err) {
      b.topupBusy = false;
      b.topupError = A.errorMessage(err);
      if (isCurrent(seq, "balance")) renderBalanceContent(seq);
      A.toast(A.errorMessage(err), "error", 5600);
    }
  }

  async function renderBalance(seq) {
    const view = document.getElementById("view");
    if (!view) return;
    view.className = "view";
    const b = S.balance;
    if (!balanceSupported()) {
      b.data = null;
      b.error = null;
      b.loading = false;
      b.initialized = false;
      view.innerHTML = balanceUnavailableHtml();
      return;
    }

    // Возврат со страницы оплаты: Vopros API редиректит на /pay/return|/pay/fail,
    // локальный сервер — сюда, в #/balance?topup=success|failed&payment_id=...
    ensureTrackerLoaded();
    const hq = parseHashQuery();
    const retKind = String(hq.topup || "").toLowerCase();
    const retPaymentId = String(hq.payment_id || "");
    let needWatchDelay = null;
    if (retKind === "failed") {
      finishTopupFailed("", retPaymentId);
    } else if (retKind === "success") {
      const existing = b.tracker && b.tracker.phase === "waiting" ? b.tracker : null;
      const existingMatches = !!(existing && (!retPaymentId || !existing.paymentId || String(existing.paymentId) === String(retPaymentId)));
      if (existingMatches) {
        if (retPaymentId && !existing.paymentId) existing.paymentId = retPaymentId;
        existing.viaReturn = true;
        b.tracker = existing;
      } else {
        const saved = loadSavedTopupTracker();
        const savedMatches = !!(saved && (!retPaymentId || !saved.paymentId || String(saved.paymentId) === String(retPaymentId)));
        if (savedMatches) {
          saved.viaReturn = true;
          b.tracker = saved;
        } else {
          b.tracker = {
            phase: "waiting", paymentId: retPaymentId, amountRub: 0, amountUsd: 0, usdMicro: 0,
            baselineMicro: null, successMicro: null, viaReturn: true, startedAt: Date.now(), finishedAt: null, message: "",
          };
        }
      }
      saveTopupTracker();
      clearBalanceReturnQuery();
      needWatchDelay = 1000;
    }

    view.innerHTML = '<div class="page-narrow" id="balance-page"></div>';
    bindBalanceEvents(seq);
    const page = document.getElementById("balance-page");
    const hasCached = !!b.data;
    b.loading = true;
    if (hasCached) {
      page.innerHTML = balanceContentHtml();
    } else {
      page.innerHTML = '<div class="chat-loading" style="min-height:46vh"><span class="spinner"></span>Запрашиваем баланс в Vopros API…</div>';
    }
    const mySeq = ++b.loadSeq;
    const results = await Promise.allSettled([A.api("/api/balance"), A.api("/api/payments")]);
    if (b.loadSeq !== mySeq || !isCurrent(seq, "balance")) {
      b.loading = false;
      return;
    }
    const balRes = results[0];
    const payRes = results[1];
    if (payRes.status === "fulfilled" && payRes.value && payRes.value.payments) b.payments = payRes.value.payments;
    let finishedOnLoad = false;
    if (balRes.status === "fulfilled" && balRes.value && balRes.value.balance) {
      applyBalanceData(balRes.value.balance, balRes.value.fetched_at, balRes.value.payments);
      b.loading = false;
      enrichTrackerFromPayments();
      if (trackerIsWaiting()) {
        finishedOnLoad = checkTrackerAfterBalance(b.data, b.fetchedAt, b.payments);
        if (!finishedOnLoad) saveTopupTracker();
      }
    } else {
      const err = balRes.status === "rejected" ? balRes.reason : new Error("Шлюз не вернул баланс.");
      b.error = A.errorMessage(err);
      b.errorCode = (err && err.code) || "";
      b.loading = false;
    }
    page.innerHTML = balanceContentHtml();
    if (!finishedOnLoad && trackerIsWaiting()) {
      startTopupWatch(needWatchDelay === null ? TOPUP_POLL_MS : needWatchDelay);
    }
  }

  // -----------------------------------------------------------------------
  // Настройки
  // -----------------------------------------------------------------------
  const MODE_CATALOG = [
    { id: "vopros", icon: "sparkles", title: "Vopros API", desc: "DeepSeek Flash для чата и Claude Code, GPT Image 2 для изображений.", rec: true },
    { id: "demo", icon: "zap", title: "Демо-режим", desc: "Локальные ответы без ключа и интернета — для знакомства." },
  ];

  let settingsForm = null;
  let settingsSeq = 0;

  function parseModelsInput(raw) {
    const seen = new Set();
    const out = [];
    for (const part of String(raw || "").split(/[\n,]+/)) {
      const m = part.trim();
      if (m && !seen.has(m)) { seen.add(m); out.push(m); }
    }
    return out;
  }

  function settingsToForm(s) {
    return {
      provider: s.provider === "demo" ? "demo" : "vopros",
      system_prompt: s.system_prompt || "",
      max_tokens: s.max_tokens === undefined || s.max_tokens === null ? 4096 : s.max_tokens,
      temperature: s.temperature === null || s.temperature === undefined ? "" : String(s.temperature),
      timeout_sec: s.timeout_sec === undefined || s.timeout_sec === null ? 120 : s.timeout_sec,
      extra_headers: JSON.stringify(s.extra_headers || {}, null, 2),
      has_key: !!s.has_key,
      key_tail: s.key_tail || "",
      apiKeyInput: "",
      clearKey: false,
      showKey: false,
      testResult: null,
      testModels: [],
    };
  }

  function currentChatModels() {
    return parseModelsInput(settingsForm ? settingsForm.models : "");
  }

  function modelSelectHtml(id, value, options, extraLabel) {
    const values = options.slice();
    if (value && !values.includes(value)) values.push(value);
    if (!values.length) values.push("");
    return `<select class="select mono" id="${id}">${values.map((v) => `<option value="${A.escAttr(v)}"${v === value ? " selected" : ""}>${A.esc(v || "—")}${extraLabel && v === "deepseek-flash" ? " — чат и Claude Code" : ""}</option>`).join("")}</select>`;
  }

  function apiKeyFieldHtml() {
    const f = settingsForm;
    const placeholder = f.has_key && !f.clearKey
      ? `Ключ сохранён (••••${f.key_tail || ""}) — оставьте пустым, чтобы не менять`
      : "Вставьте API-ключ (sk-api-…)";
    let statusHtml = "";
    if (f.has_key) {
      if (f.clearKey) {
        statusHtml = `<div class="key-status-row"><span class="badge red">Ключ будет удалён</span><span class="small muted">после сохранения настроек</span><button type="button" class="key-clear-link" id="f-key-restore">Отменить</button></div>`;
      } else {
        statusHtml = `<div class="key-status-row"><span class="badge green">${A.icon("check")}Ключ сохранён</span><span class="small muted">окончание ••••${A.esc(f.key_tail || "")}</span><button type="button" class="key-clear-link" id="f-key-clear">Удалить сохранённый ключ</button></div>`;
      }
    } else {
      statusHtml = `<div class="hint">Ключ хранится только на диске ученика в <code>data/config.json</code>, в браузер не передаётся.</div>`;
    }
    const feedbackLink = `<a class="small" style="font-weight:600;display:inline-flex;align-items:center;gap:4px" href="https://api.vopros-ii.ru/#feedback" target="_blank" rel="noopener noreferrer">Нужен код активации? Обратная связь ${A.icon("external", "icon-sm")}</a>`;
    return `<div class="field span-2">
      <div class="flex-between"><label class="label" for="f-api-key">API-ключ</label>${feedbackLink}</div>
      <div class="input-wrap">
        <input class="input mono" id="f-api-key" type="${f.showKey ? "text" : "password"}" value="${A.escAttr(f.apiKeyInput)}" placeholder="${A.escAttr(placeholder)}" autocomplete="new-password" spellcheck="false" autocapitalize="off">
        <button type="button" class="icon-btn input-action" id="f-key-toggle" title="Показать или скрыть ключ" aria-label="Показать или скрыть ключ">${A.icon(f.showKey ? "eye-off" : "eye")}</button>
      </div>
      ${statusHtml}
    </div>`;
  }

  function authTypeFieldHtml(options) {
    const f = settingsForm;
    const labels = { bearer: "Bearer-токен (Authorization: Bearer …)", "x-api-key": "Заголовок x-api-key", none: "Без авторизации" };
    const opts = options.includes(f.auth_type) ? options : [f.auth_type].concat(options);
    return `<div class="field"><label class="label" for="f-auth-type">Авторизация</label>
      <select class="select" id="f-auth-type">${opts.map((o) => `<option value="${A.escAttr(o)}"${o === f.auth_type ? " selected" : ""}>${A.esc(labels[o] || o)}</option>`).join("")}</select>
      <div class="hint">Способ передачи ключа в заголовках запроса.</div></div>`;
  }

  function advancedHtml(showClaudeModel) {
    const f = settingsForm;
    return `<details class="advanced"${settingsAdvancedOpen ? " open" : ""}>
      <summary>Дополнительные параметры</summary>
      <div class="advanced-body">
        <div class="form-grid">
          <div class="field span-2">
            <label class="label" for="f-system-prompt">Системная инструкция <span class="optional">необязательно</span></label>
            <textarea class="textarea" id="f-system-prompt" rows="3" placeholder="Например: отвечай кратко и по делу, код оформляй в блоках Markdown">${A.esc(f.system_prompt)}</textarea>
            <div class="hint">Передаётся модели перед каждым диалогом. Пустое поле — без системной инструкции.</div>
          </div>
          <div class="field">
            <label class="label" for="f-max-tokens">Лимит токенов ответа</label>
            <input class="input" id="f-max-tokens" type="number" min="16" max="32768" step="1" value="${A.escAttr(String(f.max_tokens))}">
            <div class="hint">Для «думающих» моделей держите запас: размышления тоже расходуют токены.</div>
          </div>
          <div class="field">
            <label class="label" for="f-temperature">Температура <span class="optional">0–2, пусто — по умолчанию</span></label>
            <input class="input" id="f-temperature" type="number" min="0" max="2" step="0.1" value="${A.escAttr(String(f.temperature))}" placeholder="не задано">
            <div class="hint">Чем ниже, тем стабильнее ответы. Модели Codex могут игнорировать параметр.</div>
          </div>
          <div class="field">
            <label class="label" for="f-timeout">Таймаут запроса, секунд</label>
            <input class="input" id="f-timeout" type="number" min="10" max="600" step="1" value="${A.escAttr(String(f.timeout_sec))}">
            <div class="hint">От 10 до 600 секунд. Для длинных ответов увеличьте значение.</div>
          </div>
          <div class="field">
            <label class="label" for="f-extra-headers">Дополнительные HTTP-заголовки <span class="optional">JSON</span></label>
            <textarea class="textarea mono" id="f-extra-headers" rows="3" spellcheck="false">${A.esc(f.extra_headers)}</textarea>
            <div class="hint">Например, <code>{"HTTP-Referer": "https://course.example"}</code>. Заголовки авторизации задаются выше.</div>
          </div>
        </div>
      </div>
    </details>`;
  }
  let settingsAdvancedOpen = false;

  function testResultHtml() {
    const f = settingsForm;
    if (!f.testResult) return "";
    const r = f.testResult;
    const cls = r.ok ? "ok" : r.warning ? "warn" : "err";
    const ic = r.ok ? "check" : r.warning ? "alert-triangle" : "alert-circle";
    const models = (r.models || []);
    const chips = models.length ? `<div class="test-models">${models.map((m) => `<span class="badge ${m === "gpt-image-2" ? "teal" : "accent"}">${A.esc(m)}</span>`).join("")}${models.includes("gpt-image-2") ? '<span class="small muted" style="align-self:center">gpt-image-2 — только для изображений</span>' : ""}</div>` : "";
    let extra = "";
    if (r.reply_preview) extra += `<div class="mt-8 small muted">Ответ шлюза: «${A.esc(r.reply_preview)}»</div>`;
    return `<div class="test-result ${cls}" id="test-result" role="status">${A.icon(ic)}<div class="grow"><div>${A.esc(r.message || "")}</div>${chips}${extra}</div></div>`;
  }

  function settingsFieldsHtml() {
    const f = settingsForm;
    const mode = MODE_CATALOG.find((m) => m.id === f.provider) || MODE_CATALOG[0];
    const modeCards = MODE_CATALOG.map((m) => `<button type="button" class="mode-card${f.provider === m.id ? " selected" : ""}" data-mode="${m.id}" role="radio" aria-checked="${f.provider === m.id}">
        <div class="mode-card-top"><span class="mode-card-icon">${A.icon(m.icon)}</span>${m.rec ? '<span class="rec">рекомендуется</span>' : ""}</div>
        <div class="mode-card-title">${A.esc(m.title)}</div>
        <div class="mode-card-desc">${A.esc(m.desc)}</div>
      </button>`).join("");

    let fields = "";
    if (f.provider === "demo") {
      fields = `<div class="card settings-card">
        <div class="callout">${A.icon("info")}<div><strong>Демо-режим не обращается к внешнему API.</strong> Ответы формируются локально по шаблонам: примеры кода, чек-лист отладки и подсказки по рабочему месту. Ключ Vopros API при этом сохраняется и восстановится, когда вы снова выберете Vopros API.</div></div>
      </div>`;
    } else {
      fields = `<div class="card settings-card">
        <div class="section-head">
          <div><div class="section-title">${A.icon("key")}Подключение Vopros API</div><div class="section-sub">${A.esc(mode.desc)}</div></div>
        </div>
        <div class="form-grid">
          ${apiKeyFieldHtml()}
          <div class="field span-2">
            <div class="label">Модели</div>
            <div class="hint">Чат и Claude Code: <code>deepseek-flash</code>. Изображения: <code>gpt-image-2</code>. Параметры подключения зафиксированы.</div>
          </div>
          ${advancedHtml()}
        </div>
        <div id="test-result-slot">${testResultHtml()}</div>
      </div>`;
    }

    const saveHint = f.provider === "demo"
      ? "Демо-режим включится сразу после сохранения. Сохранённый ключ и модели не потеряются."
      : "Изменения применяются сразу после сохранения. Ключ хранится локально на диске ученика.";
    return `<div class="card settings-card">
        <div class="section-head">
          <div><div class="section-title">${A.icon("server")}Режим работы</div><div class="section-sub">Vopros API или локальный демо-режим</div></div>
        </div>
        <div class="mode-grid" role="radiogroup" aria-label="Режим работы">${modeCards}</div>
      </div>
      ${fields}
      <div class="save-bar">
        <div class="save-bar-text">${A.esc(saveHint)}</div>
        <div class="form-actions">
          <button type="button" class="btn btn-secondary" id="test-connection-btn">${A.icon("plug")}Проверить подключение</button>
          <button type="button" class="btn btn-primary" id="save-settings-btn">${A.icon("save")}Сохранить настройки</button>
        </div>
      </div>`;
  }

  function readSettingsForm() {
    const f = settingsForm;
    if (!f) return;
    const v = (id) => { const el = document.getElementById(id); return el ? el.value : undefined; };
    let x;
    if ((x = v("f-api-key")) !== undefined) f.apiKeyInput = x;
    if ((x = v("f-system-prompt")) !== undefined) f.system_prompt = x;
    if ((x = v("f-max-tokens")) !== undefined) f.max_tokens = x;
    if ((x = v("f-temperature")) !== undefined) f.temperature = x;
    if ((x = v("f-timeout")) !== undefined) f.timeout_sec = x;
    if ((x = v("f-extra-headers")) !== undefined) f.extra_headers = x;
    if (f.apiKeyInput.trim()) f.clearKey = false;
  }

  function updateModelSelectsFromInput() {
    const f = settingsForm;
    readSettingsForm();
    const models = parseModelsInput(f.models);
    const defSel = document.getElementById("f-default-model");
    if (defSel) {
      let current = f.default_model;
      if (!models.includes(current)) current = models[0] || "";
      defSel.innerHTML = (models.length ? models : [""]).map((m) => `<option value="${A.escAttr(m)}"${m === current ? " selected" : ""}>${A.esc(m || "—")}</option>`).join("");
      f.default_model = current;
    }
    const claudeSel = document.getElementById("f-claude-model");
    if (claudeSel) {
      const opts = models.filter((m) => f.provider !== "vopros" || !/codex|gpt-5|image/i.test(m));
      let current = f.claude_model;
      if (current && !opts.includes(current)) opts.push(current);
      if (!opts.length) opts.push("");
      if (!opts.includes(current)) current = opts[0];
      claudeSel.innerHTML = opts.map((m) => `<option value="${A.escAttr(m)}"${m === current ? " selected" : ""}>${A.esc(m || "—")}${m === "deepseek-flash" ? " — чат и Claude Code" : ""}</option>`).join("");
      f.claude_model = current;
    }
  }

  function validateSettingsForm() {
    const f = settingsForm;
    readSettingsForm();
    if (f.provider === "demo") return "";
    if (!f.has_key && !f.apiKeyInput.trim()) return "Укажите API-ключ Vopros API или получите код активации.";
    if (f.has_key && f.clearKey && !f.apiKeyInput.trim()) return "Вы удаляете сохранённый ключ. Введите новый ключ или нажмите «Отменить» рядом с ключом.";
    const maxTokens = Number(f.max_tokens);
    if (!Number.isInteger(maxTokens) || maxTokens < 16 || maxTokens > 32768) return "Лимит токенов ответа должен быть целым числом от 16 до 32 768.";
    const timeout = Number(f.timeout_sec);
    if (!Number.isInteger(timeout) || timeout < 10 || timeout > 600) return "Таймаут должен быть целым числом от 10 до 600 секунд.";
    if (String(f.temperature).trim() !== "") {
      const temp = Number(f.temperature);
      if (!Number.isFinite(temp) || temp < 0 || temp > 2) return "Температура должна быть числом от 0 до 2 или пустой.";
    }
    const headersText = String(f.extra_headers || "").trim();
    if (headersText) {
      try {
        const parsed = JSON.parse(headersText);
        if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return "Дополнительные заголовки должны быть JSON-объектом, например {\"HTTP-Referer\": \"https://example.com\"}.";
      } catch (_e) {
        return "Дополнительные заголовки: некорректный JSON.";
      }
    }
    return "";
  }

  function buildSettingsPayload() {
    const f = settingsForm;
    readSettingsForm();
    if (f.provider === "demo") return { provider: "demo", setup_complete: true };
    const payload = {
      provider: "vopros",
      system_prompt: f.system_prompt,
      max_tokens: Number(f.max_tokens),
      temperature: String(f.temperature).trim() === "" ? null : Number(f.temperature),
      timeout_sec: Number(f.timeout_sec),
      extra_headers: String(f.extra_headers || "").trim() || "{}",
      setup_complete: true,
    };
    if (f.clearKey) payload.clear_key = true;
    else if (f.apiKeyInput.trim()) payload.api_key = f.apiKeyInput.trim();
    return payload;
  }

  function renderSettingsDynamic() {
    const dyn = document.getElementById("settings-dynamic");
    if (!dyn || !settingsForm) return;
    dyn.innerHTML = settingsFieldsHtml();
    const formEl = document.getElementById("settings-form");
    if (formEl) formEl.dataset.advancedOpen = "";
  }

  function selectSettingsMode(mode) {
    const f = settingsForm;
    if (!f || f.provider === mode || !["vopros", "demo"].includes(mode)) return;
    readSettingsForm();
    f.provider = mode;
    f.testResult = null;
    f.testModels = [];
    settingsAdvancedOpen = false;
    renderSettingsDynamic();
  }

  function clearTestResult() {
    if (!settingsForm) return;
    settingsForm.testResult = null;
    settingsForm.testModels = [];
    const slot = document.getElementById("test-result-slot");
    if (slot) slot.innerHTML = "";
  }

  function bindSettingsForm() {
    const formEl = document.getElementById("settings-form");
    if (!formEl) return;
    let testBusy = false;

    formEl.addEventListener("click", async (e) => {
      const modeCard = e.target.closest(".mode-card");
      if (modeCard) {
        selectSettingsMode(modeCard.dataset.mode);
        return;
      }
      if (e.target.closest("#f-key-toggle")) {
        readSettingsForm();
        settingsForm.showKey = !settingsForm.showKey;
        const input = document.getElementById("f-api-key");
        const btn = e.target.closest("#f-key-toggle");
        if (input) input.type = settingsForm.showKey ? "text" : "password";
        if (btn) btn.innerHTML = A.icon(settingsForm.showKey ? "eye-off" : "eye");
        return;
      }
      if (e.target.closest("#f-key-clear")) {
        readSettingsForm();
        settingsForm.clearKey = true;
        settingsForm.apiKeyInput = "";
        clearTestResult();
        renderSettingsDynamic();
        return;
      }
      if (e.target.closest("#f-key-restore")) {
        readSettingsForm();
        settingsForm.clearKey = false;
        clearTestResult();
        renderSettingsDynamic();
        return;
      }
      if (e.target.closest("#test-connection-btn")) {
        if (testBusy) return;
        const err = validateSettingsForm();
        if (err) { A.toast(err, "warning", 4500); return; }
        const payload = buildSettingsPayload();
        const btn = e.target.closest("#test-connection-btn");
        testBusy = true;
        btn.disabled = true;
        btn.innerHTML = '<span class="spinner" style="width:15px;height:15px"></span>Проверяю…';
        try {
          const res = await A.api("/api/settings/test", { method: "POST", body: payload });
          if (!settingsForm) return;
          settingsForm.testResult = res.result || { ok: false, message: "Шлюз не вернул результат проверки." };
          settingsForm.testModels = (res.result && res.result.models) || [];
          const slot = document.getElementById("test-result-slot");
          if (slot) slot.innerHTML = testResultHtml();
        } catch (err2) {
          if (!settingsForm) return;
          settingsForm.testResult = { ok: false, message: A.errorMessage(err2), models: [] };
          settingsForm.testModels = [];
          const slot = document.getElementById("test-result-slot");
          if (slot) slot.innerHTML = testResultHtml();
        } finally {
          testBusy = false;
          if (btn && btn.isConnected) {
            btn.disabled = false;
            btn.innerHTML = `${A.icon("plug")}Проверить подключение`;
          }
        }
        return;
      }
      if (e.target.closest("#save-settings-btn")) {
        const err = validateSettingsForm();
        if (err) { A.toast(err, "warning", 4500); return; }
        const payload = buildSettingsPayload();
        const btn = e.target.closest("#save-settings-btn");
        if (btn.disabled) return;
        btn.disabled = true;
        btn.innerHTML = '<span class="spinner" style="width:15px;height:15px;border-top-color:#fff"></span>Сохраняю…';
        try {
          const res = await A.api("/api/settings", { method: "PUT", body: payload });
          A.applySettingsPayload(res);
          settingsForm = settingsToForm(S.settings || {});
          if (!isCurrent(settingsSeq, "settings")) return;
          renderSettingsDynamic();
          A.toast("Настройки сохранены и применены.", "success", 3200);
          handleRoute();
        } catch (err2) {
          A.toast(A.errorMessage(err2), "error", 6000);
          if (btn && btn.isConnected) {
            btn.disabled = false;
            btn.innerHTML = `${A.icon("save")}Сохранить настройки`;
          }
        }
      }
    });

    formEl.addEventListener("input", (e) => {
      if (e.target && e.target.id === "f-api-key" && settingsForm) settingsForm.clearKey = false;
      readSettingsForm();
      clearTestResult();
    });

    formEl.addEventListener("change", () => {
      clearTestResult();
    });
  }

  function aboutCardHtml() {
    const st = S.status || {};
    const app = S.app || {};
    return `<div class="card settings-card" id="about-card">
      <div class="section-head"><div><div class="section-title">${A.icon("info")}О рабочем месте</div><div class="section-sub">Локальная portable-версия</div></div></div>
      <div class="about-grid">
        <div class="about-item"><div class="about-label">Версия</div><div class="about-value">${A.esc(app.version || A.version || "—")}</div></div>
        <div class="about-item"><div class="about-label">Адрес локального сервера</div><div class="about-value mono">${A.esc(location.origin)}</div></div>
        <div class="about-item" style="grid-column:1/-1"><div class="about-label">Папка данных (чаты, проекты, настройки и API-ключ)</div><div class="about-value mono">${A.esc(app.data_dir || "—")}</div></div>
      </div>
      <div class="form-actions mt-16">
        <button type="button" class="btn btn-secondary btn-sm" id="open-data-folder-btn">${A.icon("folder-open")}Открыть папку данных</button>
        <a class="btn btn-secondary btn-sm" href="https://api.vopros-ii.ru/dashboard" target="_blank" rel="noopener noreferrer">${A.icon("external")}Кабинет Vopros API</a>
        <a class="btn btn-secondary btn-sm" href="https://api.vopros-ii.ru/docs" target="_blank" rel="noopener noreferrer">${A.icon("book")}Документация Vopros API</a>
      </div>
      <div class="hint mt-12">Для резервной копии скопируйте папку данных целиком (при остановленном сервере) или отдельно папку <code>projects</code> с вашими файлами и <code>workspace.db</code> с историей чатов. При обновлении через <code>install.bat</code> папка <code>data</code> сохраняется.</div>
    </div>`;
  }

  function bindAboutCard() {
    const btn = document.getElementById("open-data-folder-btn");
    if (!btn) return;
    btn.addEventListener("click", async () => {
      try {
        await A.api("/api/open-data-folder", { method: "POST", body: {} });
      } catch (err) {
        A.toast(A.errorMessage(err), "error", 5000);
      }
    });
  }

  async function renderSettings(seq) {
    const view = document.getElementById("view");
    if (!view) return;
    view.className = "view";
    settingsSeq = seq;
    view.innerHTML = '<div class="chat-loading" style="min-height:50vh"><span class="spinner"></span>Загружаем настройки…</div>';
    try {
      const res = await A.api("/api/settings");
      if (!isCurrent(seq, "settings")) return;
      S.settings = res.settings || S.settings;
    } catch (err) {
      if (!isCurrent(seq, "settings")) return;
      A.toast(A.errorMessage(err), "error");
    }
    if (!S.settings) {
      view.innerHTML = '<div class="page-narrow"><div class="card card-pad"><div class="empty-block"><div class="empty-title">Настройки недоступны</div><p>Попробуйте обновить страницу.</p></div></div></div>';
      return;
    }
    settingsForm = settingsToForm(S.settings);
    settingsAdvancedOpen = false;
    view.innerHTML = `<div class="page-narrow settings-wrap">
      <form id="settings-form" autocomplete="off" novalidate>
        <div id="settings-dynamic"></div>
      </form>
      ${aboutCardHtml()}
    </div>`;
    renderSettingsDynamic();
    bindSettingsForm();
    bindAboutCard();
  }

  // -----------------------------------------------------------------------
  // Справка
  // -----------------------------------------------------------------------
  function openHelpModal() {
    const dataDir = (S.app && S.app.data_dir) || "data";
    A.openModal({
      title: "Краткая справка",
      size: "lg",
      body: `<div class="modal-help">
        <h3>С чего начать</h3>
        <ul>
          <li><strong>Настройки</strong> — укажите API-ключ Vopros API один раз. Он сохранится на диске ученика, в браузер ключ не передаётся.</li>
          <li><strong>Чат с ИИ</strong> — задавайте вопросы: модель <code>deepseek-flash</code> сначала показывает размышления, затем ответ.</li>
          <li><strong>Проекты</strong> — создавайте файлы и папки, редактируйте код, загружайте файлы, генерируйте изображения <code>gpt-image-2</code> и скачивайте проект ZIP-архивом.</li>
          <li><strong>Claude Code</strong> — портативный CLI уже входит в рабочее место: выберите проект и нажмите «Запустить Claude Code», подключение настроится само.</li>
          <li><strong>Баланс</strong> — остаток Vopros API, пополнение через СБП (от 300 до 10 000 ₽) и история созданных счетов через API баланса.</li>
          <li><strong>Код активации</strong> — если кода нет или он не подходит, запросите его через <a href="https://api.vopros-ii.ru/#feedback" target="_blank" rel="noopener noreferrer">форму обратной связи</a>.</li>
        </ul>
        <h3>Горячие клавиши</h3>
        <ul>
          <li><kbd>Enter</kbd> — отправить сообщение в чате, <kbd>Shift</kbd>+<kbd>Enter</kbd> — новая строка.</li>
          <li><kbd>Ctrl</kbd>+<kbd>S</kbd> — сохранить открытый файл в редакторе.</li>
          <li><kbd>Tab</kbd> / <kbd>Shift</kbd>+<kbd>Tab</kbd> — увеличить или уменьшить отступ в редакторе.</li>
          <li><kbd>Esc</kbd> — закрыть диалоговое окно или список диалогов на узком экране.</li>
        </ul>
        <h3>Где хранятся данные</h3>
        <p>Чаты, проекты, настройки и API-ключ лежат в папке <code>${A.esc(dataDir)}</code> на этом компьютере. При обновлении через <code>install.bat</code> папка <code>data</code> сохраняется; при удалении программы данные можно оставить или удалить по запросу.</p>
        <h3>Полезные ссылки</h3>
        <ul>
          <li><a href="https://api.vopros-ii.ru/dashboard" target="_blank" rel="noopener noreferrer">Кабинет Vopros API</a> — ключи, баланс, история списаний.</li>
          <li><a href="https://api.vopros-ii.ru/docs" target="_blank" rel="noopener noreferrer">Документация Vopros API</a> — модели, эндпоинты, ошибки.</li>
          <li><a href="https://api.vopros-ii.ru/#feedback" target="_blank" rel="noopener noreferrer">Обратная связь</a> — запрос кода активации и вопросы администратору.</li>
        </ul>
      </div>`,
      footer: `<button type="button" class="btn btn-primary" data-modal-close>Понятно</button>`,
    });
  }

  // -----------------------------------------------------------------------
  // Инициализация
  // -----------------------------------------------------------------------
  function bindGlobalEvents() {
    const menuBtn = document.getElementById("menu-toggle");
    if (menuBtn) menuBtn.addEventListener("click", toggleSidebar);
    const closeBtn = document.getElementById("sidebar-close");
    if (closeBtn) closeBtn.addEventListener("click", closeSidebar);
    const overlay = document.getElementById("sidebar-overlay");
    if (overlay) overlay.addEventListener("click", closeSidebar);
    A.$$(".nav-item").forEach((item) => item.addEventListener("click", closeSidebar));

    const themeBtn = document.getElementById("theme-toggle");
    if (themeBtn) themeBtn.addEventListener("click", A.toggleTheme);

    const sidebarStatus = document.getElementById("sidebar-status");
    if (sidebarStatus) sidebarStatus.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-side-action]");
      if (!btn) return;
      if (btn.dataset.sideAction === "open-settings") location.hash = "#/settings";
      else if (btn.dataset.sideAction === "enable-demo") enableDemoMode();
    });

    const statusPill = document.getElementById("topbar-status");
    if (statusPill) statusPill.addEventListener("click", () => { location.hash = "#/settings"; });
    const helpBtn = document.getElementById("help-btn");
    if (helpBtn) helpBtn.addEventListener("click", openHelpModal);

    window.addEventListener("hashchange", () => { handleRoute(); });
    window.addEventListener("beforeunload", (e) => {
      if (A.projects && A.projects.hasUnsaved()) {
        e.preventDefault();
        e.returnValue = "";
      }
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && S.sidebarOpen) closeSidebar();
    });
    window.addEventListener("resize", () => {
      if (window.innerWidth > 980 && S.sidebarOpen) closeSidebar();
    });
  }

  async function init() {
    A.initTheme();
    bindGlobalEvents();
    try {
      const boot = await A.api("/api/bootstrap");
      S.app = boot.app || {};
      S.status = boot.status || null;
      S.settings = boot.settings || null;
      S.stats = boot.stats || null;
      S.conversations = boot.conversations || [];
      S.projects = boot.projects || [];
      S.onboardingRequired = !!boot.onboarding_required;
      if (S.status) S.status.onboarding_required = S.onboardingRequired;
      updateSidebarStatus();
      updateTopbar();
      document.getElementById("boot").classList.add("hidden");
      document.getElementById("app").classList.remove("hidden");
      let initialHash = location.hash;
      if (S.onboardingRequired) {
        initialHash = "#/setup";
        history.replaceState(null, "", initialHash);
      } else if (!initialHash || initialHash === "#" || initialHash === "#/" || initialHash === "#/setup") {
        initialHash = "#/overview";
        history.replaceState(null, "", initialHash);
      }
      S.route = parseHash();
      await handleRoute();
    } catch (err) {
      if (err instanceof A.ApiError && err.status === 401) {
        showFatal("Сессия устарела. Перезагрузите страницу (F5), чтобы открыть рабочее место.");
      } else {
        showFatal(`Не удалось запустить интерфейс: ${A.errorMessage(err)}. Проверьте, что окно сервера не закрыто, и обновите страницу.`);
      }
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})(window);
