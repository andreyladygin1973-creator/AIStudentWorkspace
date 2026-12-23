/* Рабочее место ученика — общие утилиты интерфейса */
(function (global) {
  "use strict";
  const A = (global.AIWS = global.AIWS || {});

  const meta = (name) => {
    const node = document.querySelector(`meta[name="${name}"]`);
    return node ? node.content : "";
  };
  A.token = meta("aiws-token");
  A.previewToken = meta("aiws-preview-token");
  A.version = meta("aiws-version");
  A.appName = meta("aiws-name") || "Рабочее место ученика";

  A.state = {
    app: null,
    status: null,
    settings: null,
    stats: null,
    conversations: [],
    projects: [],
    onboardingRequired: false,
    route: { name: "boot", params: [] },
    routeSeq: 0,
    helpOpen: false,
    sidebarOpen: false,
    chat: {
      activeId: null,
      conversation: null,
      messages: [],
      loading: false,
      listFilter: "",
      streaming: null,
      error: null,
      draftModel: null,
      mobileListOpen: false,
      loadSeq: 0,
    },
    projectsState: {
      activeId: null,
      files: [],
      tree: [],
      treeInfo: {},
      truncated: false,
      selectedFolder: "",
      collapsed: new Set(),
      loading: false,
      uploading: false,
      loadSeq: 0,
    },
    editor: {
      path: null,
      content: "",
      original: "",
      dirty: false,
      binary: false,
      editable: false,
      size: 0,
      encoding: "",
      image: false,
      imageUrl: null,
      htmlPreview: false,
      previewNonce: 0,
      loading: false,
      saving: false,
    },
    claude: {
      status: null,
      loading: false,
      error: null,
      selectedProjectId: null,
      loadSeq: 0,
    },
    balance: {
      data: null,
      fetchedAt: null,
      error: null,
      errorCode: "",
      payments: [],
      loading: false,
      initialized: false,
      loadSeq: 0,
      amount: "1000",
      topupResult: null,
      topupError: "",
      topupBusy: false,
      tracker: null,
    },
    onboarding: {
      provider: "vopros",
      baseUrl: "https://api.vopros-ii.ru",
      mode: "code",
      busy: false,
      error: "",
      showKey: false,
      clearKeyPending: false,
    },
  };

  // -----------------------------------------------------------------------
  // Базовые помощники
  // -----------------------------------------------------------------------
  A.$ = (sel, root) => (root || document).querySelector(sel);
  A.$$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));
  A.icon = function (name, cls) {
    return `<svg class="icon${cls ? " " + cls : ""}" aria-hidden="true"><use href="#i-${name}"></use></svg>`;
  };
  const ESC_MAP = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
  A.esc = function (value) {
    return String(value == null ? "" : value).replace(/[&<>"']/g, (ch) => ESC_MAP[ch]);
  };
  A.escAttr = A.esc;
  A.debounce = function (fn, ms) {
    let timer = null;
    return function (...args) {
      clearTimeout(timer);
      timer = setTimeout(() => fn.apply(this, args), ms);
    };
  };
  A.sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  A.plural = function (n, one, few, many) {
    const abs = Math.abs(Number(n) || 0) % 100;
    const last = abs % 10;
    if (abs > 10 && abs < 20) return many;
    if (last === 1) return one;
    if (last >= 2 && last <= 4) return few;
    return many;
  };
  A.fmtNum = function (n) {
    return Number(n || 0).toLocaleString("ru-RU");
  };
  A.fmtTokens = function (n) {
    return A.fmtNum(n);
  };
  A.fmtUsd = function (value) {
    if (value === null || value === undefined || Number.isNaN(Number(value))) return "—";
    const v = Number(value);
    if (v === 0) return "$0.00";
    const abs = Math.abs(v);
    if (abs < 0.01) {
      let s = v.toFixed(6).replace(/0+$/, "");
      return (v < 0 ? "-$" : "$") + s.replace("-", "");
    }
    return (v < 0 ? "-$" : "$") + abs.toFixed(2);
  };
  /** Баланс: до 6 знаков после точки (как в API Vopros). */
  A.fmtBalanceUsd = function (value) {
    if (value === null || value === undefined || Number.isNaN(Number(value))) return "—";
    const v = Number(value);
    const sign = v < 0 ? "-" : "";
    const abs = Math.abs(v);
    if (abs >= 100) return sign + "$" + abs.toLocaleString("ru-RU", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    return sign + "$" + abs.toFixed(6);
  };
  A.fmtRub = function (value) {
    if (value === null || value === undefined || Number.isNaN(Number(value))) return "—";
    return Number(value).toLocaleString("ru-RU", { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + " ₽";
  };
  A.fmtRate = function (value) {
    if (value === null || value === undefined || Number.isNaN(Number(value))) return "—";
    return Number(value).toLocaleString("ru-RU", { minimumFractionDigits: 4, maximumFractionDigits: 4 }) + " ₽/$";
  };
  A.fmtBytes = function (bytes) {
    const n = Number(bytes) || 0;
    if (n < 1024) return `${n} Б`;
    if (n < 1024 * 1024) return `${(n / 1024).toFixed(n < 10240 ? 1 : 0)} КБ`;
    return `${(n / (1024 * 1024)).toFixed(n < 10 * 1024 * 1024 ? 2 : 1)} МБ`;
  };
  A.parseDate = function (iso) {
    if (!iso) return null;
    const d = new Date(iso);
    return Number.isNaN(d.getTime()) ? null : d;
  };
  A.formatClock = function (iso) {
    const d = A.parseDate(iso);
    if (!d) return "";
    return d.toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" });
  };
  A.formatListTime = function (iso) {
    const d = A.parseDate(iso);
    if (!d) return "";
    const now = new Date();
    const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate());
    const startOfDate = new Date(d.getFullYear(), d.getMonth(), d.getDate());
    const diffDays = Math.round((startOfToday - startOfDate) / 86400000);
    if (diffDays === 0) return A.formatClock(iso);
    if (diffDays === 1) return "вчера";
    if (diffDays > 1 && diffDays < 7) return d.toLocaleDateString("ru-RU", { weekday: "short" });
    return d.toLocaleDateString("ru-RU", { day: "2-digit", month: "2-digit", year: d.getFullYear() === now.getFullYear() ? undefined : "2-digit" });
  };
  A.formatDateTime = function (iso) {
    const d = A.parseDate(iso);
    if (!d) return "";
    return d.toLocaleDateString("ru-RU", { day: "numeric", month: "long" }) + ", " + A.formatClock(iso);
  };
  A.formatShortDate = function (iso) {
    const d = A.parseDate(iso);
    if (!d) return "";
    return d.toLocaleDateString("ru-RU", { day: "2-digit", month: "2-digit", year: "numeric" });
  };

  // -----------------------------------------------------------------------
  // API
  // -----------------------------------------------------------------------
  class ApiError extends Error {
    constructor(message, status, code, data) {
      super(message);
      this.name = "ApiError";
      this.status = status || 0;
      this.code = code || "error";
      this.data = data || null;
    }
  }
  A.ApiError = ApiError;

  A.api = async function (path, options = {}) {
    const opts = {
      method: options.method || "GET",
      headers: Object.assign({ "X-AIWS-Token": A.token }, options.headers || {}),
    };
    if (options.signal) opts.signal = options.signal;
    if (options.rawBody !== undefined) {
      opts.headers["Content-Type"] = options.contentType || "application/octet-stream";
      opts.body = options.rawBody;
    } else if (options.body !== undefined) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(options.body);
    }
    let resp;
    try {
      resp = await fetch(path, opts);
    } catch (err) {
      if (err && err.name === "AbortError") throw err;
      throw new ApiError("Не удалось соединиться с локальным сервером. Проверьте, что окно «Рабочее место ученика» не закрыто.", 0, "network");
    }
    const ctype = (resp.headers.get("content-type") || "").toLowerCase();
    if (!resp.ok) {
      let message = `Ошибка запроса (${resp.status})`;
      let code = "error";
      let data = null;
      if (ctype.includes("application/json")) {
        try {
          data = await resp.json();
          if (data && data.error) {
            message = data.error.message || message;
            code = data.error.code || code;
          } else if (data && data.message) {
            message = data.message;
          }
        } catch (_e) { /* ignore */ }
      }
      if (resp.status === 401 && code === "unauthorized") message = "Сессия устарела. Перезагрузите страницу (F5).";
      throw new ApiError(message, resp.status, code, data);
    }
    if (options.responseType === "blob") return resp.blob();
    if (ctype.includes("application/json")) return resp.json();
    return resp;
  };

  A.errorMessage = function (err) {
    if (!err) return "Неизвестная ошибка";
    if (err.name === "AbortError") return "Операция отменена";
    return err.message || String(err);
  };

  // -----------------------------------------------------------------------
  // Тема
  // -----------------------------------------------------------------------
  A.initTheme = function () {
    let saved = null;
    try { saved = localStorage.getItem("aiws_theme"); } catch (_e) { /* ignore */ }
    const prefersDark = global.matchMedia && global.matchMedia("(prefers-color-scheme: dark)").matches;
    A.applyTheme(saved === "dark" || saved === "light" ? saved : prefersDark ? "dark" : "light");
  };
  A.applyTheme = function (theme) {
    document.documentElement.dataset.theme = theme;
    try { localStorage.setItem("aiws_theme", theme); } catch (_e) { /* ignore */ }
    const btn = document.getElementById("theme-toggle");
    if (btn) {
      btn.innerHTML = theme === "dark"
        ? `${A.icon("sun")}<span>Светлая тема</span>`
        : `${A.icon("moon")}<span>Тёмная тема</span>`;
    }
  };
  A.toggleTheme = function () {
    A.applyTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark");
  };

  // -----------------------------------------------------------------------
  // Уведомления (toasts)
  // -----------------------------------------------------------------------
  A.toast = function (message, type = "info", duration = 4200) {
    const root = document.getElementById("toasts");
    if (!root) return;
    const iconName = { success: "check", error: "alert-circle", warning: "alert-triangle", info: "info" }[type] || "info";
    const node = document.createElement("div");
    node.className = `toast ${type}`;
    node.setAttribute("role", type === "error" ? "alert" : "status");
    node.innerHTML = `${A.icon(iconName)}<div class="toast-text">${A.esc(message)}</div>`;
    root.appendChild(node);
    while (root.children.length > 4) root.removeChild(root.firstElementChild);
    setTimeout(() => {
      node.classList.add("out");
      setTimeout(() => node.remove(), 240);
    }, Math.max(2000, duration));
  };

  // -----------------------------------------------------------------------
  // Модальные окна
  // -----------------------------------------------------------------------
  let modalState = null;

  A.openModal = function (opts) {
    const root = document.getElementById("modal-root");
    if (!root) return null;
    if (modalState) modalState.close(null);
    const prevFocus = document.activeElement && document.activeElement !== document.body ? document.activeElement : null;
    const title = opts.title || "";
    const sizeClass = opts.size ? ` modal-${opts.size}` : "";
    const dismissible = opts.dismissible !== false;
    root.innerHTML = `<div class="modal-overlay" data-modal-overlay>
      <div class="modal${sizeClass}" role="dialog" aria-modal="true" aria-label="${A.escAttr(title)}">
        <div class="modal-head">
          <div class="modal-title">${A.esc(title)}</div>
          ${dismissible ? `<button type="button" class="icon-btn sm" data-modal-close aria-label="Закрыть">${A.icon("x")}</button>` : ""}
        </div>
        <div class="modal-body">${opts.body || ""}</div>
        ${opts.footer ? `<div class="modal-foot">${opts.footer}</div>` : ""}
      </div>
    </div>`;
    const overlay = root.firstElementChild;
    const modal = overlay.querySelector(".modal");
    let resolveClosed;
    const closed = new Promise((resolve) => { resolveClosed = resolve; });
    const state = { overlay, modal, close: null, cleanup: null };
    state.close = function (result = null) {
      if (modalState !== state) return;
      modalState = null;
      try { if (typeof state.cleanup === "function") state.cleanup(); } catch (_e) { /* ignore */ }
      root.innerHTML = "";
      resolveClosed(result);
      // Возвращаем фокус туда, где он был до открытия окна (например, в редактор кода),
      // чтобы после отмены продолжить печатать и использовать Ctrl+S.
      if (prevFocus && prevFocus.isConnected && typeof prevFocus.focus === "function") {
        try { prevFocus.focus({ preventScroll: true }); } catch (_e) { try { prevFocus.focus(); } catch (_e2) { /* ignore */ } }
      }
    };
    modalState = state;
    overlay.addEventListener("mousedown", (e) => {
      if (e.target === overlay && dismissible) state.close(null);
    });
    overlay.querySelectorAll("[data-modal-close]").forEach((btn) => {
      btn.addEventListener("click", () => { if (dismissible) state.close(null); });
    });
    setTimeout(() => {
      const focusable = modal.querySelector("[data-autofocus], input:not([type=hidden]):not([disabled]), textarea:not([disabled]), select:not([disabled]), .modal-foot .btn-primary, .modal-foot .btn-danger");
      if (focusable) {
        try { focusable.focus(); } catch (_e) { /* ignore */ }
      }
    }, 30);
    if (typeof opts.onMount === "function") {
      try { opts.onMount({ modal, overlay, close: state.close, closed }); } catch (err) { console.error(err); }
    }
    return { modal, overlay, close: state.close, closed };
  };

  A.closeModal = function () {
    if (modalState) modalState.close(null);
  };

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && modalState) {
      // Модальные окна с закрытием по Escape: подтверждения и запросы.
      const overlay = modalState.overlay;
      if (overlay && overlay.dataset.locked !== "1") {
        e.preventDefault();
        modalState.close(null);
      }
    }
  });

  A.promptModal = function (opts) {
    return new Promise((resolve) => {
      let done = false;
      const finish = (value) => {
        if (done) return;
        done = true;
        resolve(value);
      };
      const multiline = !!opts.multiline;
      const value = opts.value == null ? "" : String(opts.value);
      const inputHtml = multiline
        ? `<textarea class="textarea${opts.mono ? " mono" : ""}" id="modal-input" rows="${opts.rows || 3}" placeholder="${A.escAttr(opts.placeholder || "")}">${A.esc(value)}</textarea>`
        : `<input class="input${opts.mono ? " mono" : ""}" id="modal-input" type="text" value="${A.escAttr(value)}" placeholder="${A.escAttr(opts.placeholder || "")}" autocomplete="off" spellcheck="false">`;
      const handle = A.openModal({
        title: opts.title || "Введите значение",
        size: opts.size || "",
        body: `${opts.intro ? `<p>${opts.intro}</p>` : ""}
          ${opts.icon ? `<div class="modal-icon ${opts.iconClass || ""}">${A.icon(opts.icon)}</div>` : ""}
          <div class="field" style="margin-bottom:4px">
            ${opts.label ? `<label class="label" for="modal-input">${A.esc(opts.label)}</label>` : ""}
            ${inputHtml}
            ${opts.hint ? `<div class="hint">${opts.hint}</div>` : ""}
            <div class="modal-error" id="modal-error"></div>
          </div>`,
        footer: `<button type="button" class="btn btn-ghost" data-modal-close>${A.esc(opts.cancelText || "Отмена")}</button>
          <button type="button" class="btn ${opts.danger ? "btn-danger" : "btn-primary"}" id="modal-submit">${A.esc(opts.confirmText || "Продолжить")}</button>`,
        onMount: ({ modal, close }) => {
          const input = modal.querySelector("#modal-input");
          const errorBox = modal.querySelector("#modal-error");
          const submitBtn = modal.querySelector("#modal-submit");
          let busy = false;
          const submit = async () => {
            if (busy) return;
            const raw = input.value.trim();
            errorBox.textContent = "";
            let error = "";
            try {
              if (opts.validate) {
                const res = opts.validate(raw);
                if (res && typeof res.then === "function") {
                  busy = true;
                  submitBtn.disabled = true;
                  const awaited = await res;
                  if (typeof awaited === "string" && awaited) error = awaited;
                } else if (typeof res === "string" && res) {
                  error = res;
                }
              }
            } catch (err) {
              error = A.errorMessage(err);
            } finally {
              busy = false;
              submitBtn.disabled = false;
            }
            if (error) {
              errorBox.textContent = error;
              input.focus();
              return;
            }
            finish(raw);
            close();
          };
          submitBtn.addEventListener("click", submit);
          input.addEventListener("keydown", (e) => {
            if (e.key === "Enter" && (!multiline || e.ctrlKey || e.metaKey)) {
              e.preventDefault();
              submit();
            }
          });
          input.addEventListener("input", () => { if (errorBox.textContent) errorBox.textContent = ""; });
        },
      });
      handle.closed.then(() => finish(null));
    });
  };

  A.confirmModal = function (opts) {
    return new Promise((resolve) => {
      let done = false;
      const finish = (value) => {
        if (done) return;
        done = true;
        resolve(value);
      };
      const handle = A.openModal({
        title: opts.title || "Подтвердите действие",
        body: `${opts.icon ? `<div class="modal-icon ${opts.iconClass || "warn"}">${A.icon(opts.icon)}</div>` : ""}
          ${opts.html || `<p>${A.esc(opts.message || "")}</p>`}`,
        footer: `${opts.footNote ? `<span class="foot-left small muted">${A.esc(opts.footNote)}</span>` : ""}
          <button type="button" class="btn btn-ghost" data-modal-close>${A.esc(opts.cancelText || "Отмена")}</button>
          <button type="button" class="btn ${opts.danger ? "btn-danger" : "btn-primary"}" id="modal-confirm">${A.esc(opts.confirmText || "Подтвердить")}</button>`,
        onMount: ({ modal, close }) => {
          modal.querySelector("#modal-confirm").addEventListener("click", () => { finish(true); close(); });
        },
      });
      handle.closed.then(() => finish(false));
    });
  };

  // -----------------------------------------------------------------------
  // Копирование в буфер
  // -----------------------------------------------------------------------
  A.copyText = async function (text) {
    const value = String(text == null ? "" : text);
    try {
      if (navigator.clipboard && global.isSecureContext) {
        await navigator.clipboard.writeText(value);
        return true;
      }
    } catch (_e) { /* fallback */ }
    try {
      const ta = document.createElement("textarea");
      ta.value = value;
      ta.setAttribute("readonly", "readonly");
      ta.style.position = "fixed";
      ta.style.left = "-9999px";
      ta.style.top = "0";
      document.body.appendChild(ta);
      ta.select();
      const ok = document.execCommand("copy");
      ta.remove();
      return ok;
    } catch (_e) {
      return false;
    }
  };

  // -----------------------------------------------------------------------
  // Markdown-рендерер (безопасный: HTML экранируется, ссылки только http/https/mailto)
  // -----------------------------------------------------------------------
  function inlineMarkdown(text) {
    if (!text) return "";
    let s = A.esc(String(text));
    const codeStore = [];
    s = s.replace(/`([^`\n]+)`/g, (_m, code) => {
      const idx = codeStore.length;
      codeStore.push(`<code>${code}</code>`);
      return `\u0000C${idx}\u0000`;
    });
    // Ссылки [текст](url)
    s = s.replace(/\[([^\]\n]+)\]\(([^)\s]+)(?:\s+&quot;[^)]*&quot;)?\)/g, (match, label, url) => {
      const decoded = url.replace(/&amp;/g, "&");
      if (!/^(https?:\/\/|mailto:)/i.test(decoded)) return label;
      return `<a href="${A.escAttr(decoded)}" target="_blank" rel="noopener noreferrer">${label}</a>`;
    });
    // Автоссылки на «голые» URL (вне уже созданных атрибутов)
    s = s.replace(/(^|[\s(])(https?:\/\/[^\s<)]+[^\s<).,;:!?])/g, (match, prefix, url) => {
      return `${prefix}<a href="${A.escAttr(url)}" target="_blank" rel="noopener noreferrer">${url}</a>`;
    });
    s = s.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
    s = s.replace(/__([^_]+)__/g, "<strong>$1</strong>");
    s = s.replace(/~~([^~]+)~~/g, "<del>$1</del>");
    s = s.replace(/(^|[\s(])\*([^*\n]+)\*/g, "$1<em>$2</em>");
    s = s.replace(/(^|[\s(])_([^_\n]+)_/g, "$1<em>$2</em>");
    s = s.replace(/\u0000C(\d+)\u0000/g, (_m, idx) => codeStore[Number(idx)] || "");
    return s;
  }
  A.renderInline = inlineMarkdown;

  function splitTableRow(line) {
    let s = line.trim();
    if (s.startsWith("|")) s = s.slice(1);
    if (s.endsWith("|")) s = s.slice(0, -1);
    return s.split("|").map((c) => c.trim());
  }

  function matchListLine(line) {
    const m = line.match(/^(\s*)([-*+]|\d+[.)])\s+(.*)$/);
    if (!m) return null;
    return { indent: m[1].replace(/\t/g, "  ").length, ordered: /^\d/.test(m[2]), text: m[3] };
  }

  function parseList(lines, start) {
    const first = matchListLine(lines[start]);
    if (!first) return { html: "", next: start };
    const baseIndent = first.indent;
    const ordered = first.ordered;
    let html = ordered ? "<ol>" : "<ul>";
    let i = start;
    while (i < lines.length) {
      const m = matchListLine(lines[i]);
      if (!m || m.indent !== baseIndent) break;
      let itemText = m.text;
      let childHtml = "";
      i++;
      while (i < lines.length) {
        const line = lines[i];
        if (/^\s*$/.test(line)) {
          let j = i + 1;
          while (j < lines.length && /^\s*$/.test(lines[j])) j++;
          const nm = j < lines.length ? matchListLine(lines[j]) : null;
          if (nm && nm.indent > baseIndent) { i = j; continue; }
          if (nm && nm.indent === baseIndent) { i = j; break; }
          i = j;
          break;
        }
        const nm = matchListLine(line);
        if (nm) {
          if (nm.indent > baseIndent) {
            const sub = parseList(lines, i);
            childHtml += sub.html;
            i = sub.next;
            continue;
          }
          break;
        }
        if (/^\s{2,}/.test(line)) { itemText += "\n" + line.trim(); i++; continue; }
        if (!/^\s*(#{1,4}\s|>|```|~~~)/.test(line)) { itemText += "\n" + line.trim(); i++; continue; }
        break;
      }
      html += `<li>${inlineMarkdown(itemText).replace(/\n/g, "<br>")}${childHtml}</li>`;
      const next = i < lines.length ? matchListLine(lines[i]) : null;
      if (!next || next.indent !== baseIndent) break;
    }
    html += ordered ? "</ol>" : "</ul>";
    return { html, next: i };
  }

  A.renderMarkdown = function (src) {
    if (src == null) return "";
    const text = String(src).replace(/\r\n?/g, "\n");
    const lines = text.split("\n");
    let html = "";
    let paragraph = [];
    const flushParagraph = () => {
      if (paragraph.length) {
        html += `<p>${inlineMarkdown(paragraph.join("\n")).replace(/\n/g, "<br>")}</p>`;
        paragraph = [];
      }
    };
    let i = 0;
    while (i < lines.length) {
      const line = lines[i];
      const fence = line.match(/^\s*(```+|~~~+)\s*([\w.+#-]*)\s*$/);
      if (fence) {
        flushParagraph();
        const marker = fence[1][0];
        const fenceLen = fence[1].length;
        const lang = (fence[2] || "").toLowerCase();
        const codeLines = [];
        i++;
        while (i < lines.length) {
          const closeRe = new RegExp("^\\s*" + (marker === "`" ? "`" : "~") + "{" + fenceLen + ",}\\s*$");
          if (closeRe.test(lines[i])) { i++; break; }
          codeLines.push(lines[i]);
          i++;
        }
        const code = codeLines.join("\n");
        html += `<div class="code-block"><div class="code-head"><span class="code-lang">${A.esc(lang || "код")}</span><button type="button" class="code-copy">${A.icon("copy")}<span>Копировать</span></button></div><pre><code>${A.esc(code)}</code></pre></div>`;
        continue;
      }
      if (/^\s*$/.test(line)) { flushParagraph(); i++; continue; }
      const heading = line.match(/^\s*(#{1,4})\s+(.+?)\s*#*\s*$/);
      if (heading) {
        flushParagraph();
        const lvl = heading[1].length;
        html += `<h${lvl}>${inlineMarkdown(heading[2])}</h${lvl}>`;
        i++;
        continue;
      }
      if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(line)) { flushParagraph(); html += "<hr>"; i++; continue; }
      // Таблица
      if (line.includes("|") && i + 1 < lines.length && /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?\s*$/.test(lines[i + 1])) {
        flushParagraph();
        const header = splitTableRow(line);
        const aligns = splitTableRow(lines[i + 1]).map((c) => (/^:-+:$/.test(c) ? "center" : /-+:$/.test(c) ? "right" : "left"));
        i += 2;
        const rows = [];
        while (i < lines.length && lines[i].includes("|") && !/^\s*$/.test(lines[i])) {
          rows.push(splitTableRow(lines[i]));
          i++;
        }
        html += `<div class="md-table-wrap"><table><thead><tr>${header.map((c, ci) => `<th style="text-align:${aligns[ci] || "left"}">${inlineMarkdown(c)}</th>`).join("")}</tr></thead><tbody>${rows.map((r) => `<tr>${header.map((_h, ci) => `<td style="text-align:${aligns[ci] || "left"}">${inlineMarkdown(r[ci] || "")}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
        continue;
      }
      // Цитата
      if (/^\s*>\s?/.test(line)) {
        flushParagraph();
        const quoteLines = [];
        while (i < lines.length && /^\s*>\s?/.test(lines[i])) {
          quoteLines.push(lines[i].replace(/^\s*>\s?/, ""));
          i++;
        }
        html += `<blockquote>${A.renderMarkdown(quoteLines.join("\n"))}</blockquote>`;
        continue;
      }
      // Списки
      if (matchListLine(line)) {
        flushParagraph();
        const res = parseList(lines, i);
        html += res.html;
        i = res.next > i ? res.next : i + 1;
        continue;
      }
      paragraph.push(line);
      i++;
    }
    flushParagraph();
    return html;
  };

  // -----------------------------------------------------------------------
  // Скачивание blob-ответов
  // -----------------------------------------------------------------------
  A.downloadBlob = function (blob, filename) {
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename || "file";
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 3000);
  };

  // -----------------------------------------------------------------------
  // Разное
  // -----------------------------------------------------------------------
  A.kindBadge = function (kind) {
    const map = {
      chat: ["Chat Completions", "badge"],
      responses: ["Responses API", "badge violet"],
      anthropic: ["Messages API", "badge amber"],
      custom: ["Custom API", "badge teal"],
      demo: ["Демо", "badge amber"],
    };
    const item = map[kind] || [kind || "API", "badge"];
    return `<span class="${item[1]}">${A.esc(item[0])}</span>`;
  };

  A.statusMeta = function (status) {
    if (!status) return { dot: "amber", label: "Загрузка", text: "Проверяем настройки…", type: "warn" };
    if (status.demo) {
      return { dot: "amber", label: "Демо-режим", text: "Ответы формируются локально, без обращения к шлюзу.", type: "warn" };
    }
    if (!status.configured) {
      return { dot: "red", label: "Ключ не задан", text: "Добавьте API-ключ в настройках или включите демо-режим.", type: "danger" };
    }
    if (status.provider === "vopros") {
      return { dot: "green", label: "Vopros API", text: "Ключ сохранён. Чат, изображения и Claude Code готовы к работе.", type: "ok" };
    }
    return { dot: "green", label: status.provider_label || "Подключено", text: status.message || "Шлюз настроен.", type: "ok" };
  };

  A.avatarLetter = function (text) {
    const s = String(text || "").trim();
    return s ? s[0].toUpperCase() : "•";
  };

})(window);
