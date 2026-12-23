/* Рабочее место ученика — проекты, файлы, редактор, генерация изображений */
(function (global) {
  "use strict";
  const A = global.AIWS;
  const S = A.state;
  const P = S.projectsState;
  const E = S.editor;

  const IMAGE_EXT = ["png", "jpg", "jpeg", "gif", "webp", "bmp", "svg", "ico"];
  const TEXT_EXT_HINT = ["txt", "md", "py", "js", "ts", "json", "html", "css", "csv", "xml", "yml", "yaml", "ini", "cfg", "sh", "bat", "ps1", "java", "c", "cpp", "h", "go", "rs", "sql", "toml"];

  function isCurrent(seq) {
    return S.routeSeq === seq && S.route.name === "projects";
  }
  function extOf(path) {
    const name = String(path || "").split("/").pop() || "";
    const idx = name.lastIndexOf(".");
    return idx > 0 ? name.slice(idx + 1).toLowerCase() : "";
  }
  function baseName(path) { return String(path || "").split("/").pop() || ""; }
  function parentDir(path) {
    const s = String(path || "");
    const idx = s.lastIndexOf("/");
    return idx >= 0 ? s.slice(0, idx) : "";
  }
  function joinPath(dir, name) {
    const n = String(name || "").replace(/^\/+/, "");
    return dir ? `${dir}/${n}` : n;
  }
  function isImagePath(path) { return IMAGE_EXT.includes(extOf(path)); }
  function isHtmlPath(path) { return ["html", "htm"].includes(extOf(path)); }

  function fileVisual(path) {
    const ext = extOf(path);
    if (["py", "pyw"].includes(ext)) return { icon: "file-text", cls: "ft-py" };
    if (["js", "mjs", "cjs", "ts", "tsx", "jsx"].includes(ext)) return { icon: "file-text", cls: "ft-js" };
    if (["md", "markdown", "txt", "rst"].includes(ext)) return { icon: "file-text", cls: "ft-md" };
    if (["json", "jsonl"].includes(ext)) return { icon: "file-text", cls: "ft-json" };
    if (["html", "htm", "xml", "vue", "svelte"].includes(ext)) return { icon: "file-text", cls: "ft-html" };
    if (["css", "scss", "sass", "less"].includes(ext)) return { icon: "file-text", cls: "ft-css" };
    if (IMAGE_EXT.includes(ext)) return { icon: "image", cls: "ft-img" };
    if (["zip", "rar", "7z", "tar", "gz", "bz2", "xz"].includes(ext)) return { icon: "file", cls: "ft-zip" };
    return { icon: "file", cls: "ft-default" };
  }

  function currentProject() {
    return S.projects.find((p) => p.id === P.activeId) || null;
  }

  // -----------------------------------------------------------------------
  // Дерево и список проектов
  // -----------------------------------------------------------------------
  function collectFolders(nodes, out) {
    for (const node of nodes || []) {
      if (node.type === "folder") {
        out.add(node.path);
        collectFolders(node.children, out);
      }
    }
    return out;
  }
  function findNode(nodes, path) {
    for (const node of nodes || []) {
      if (node.path === path) return node;
      if (node.type === "folder") {
        const found = findNode(node.children, path);
        if (found) return found;
      }
    }
    return null;
  }
  function updateFileSizeInTree(nodes, path, size) {
    for (const node of nodes || []) {
      if (node.path === path) { node.size = size; return true; }
      if (node.type === "folder" && updateFileSizeInTree(node.children, path, size)) return true;
    }
    return false;
  }

  function renderProjectsList() {
    const wrap = document.getElementById("projects-list");
    if (!wrap) return;
    if (!S.projects.length) {
      wrap.innerHTML = '<div class="conv-empty" style="padding:18px 8px">Проектов пока нет.<br>Создайте первый!</div>';
      return;
    }
    wrap.innerHTML = S.projects.map((p) => {
      const active = p.id === P.activeId;
      return `<button type="button" class="project-item${active ? " active" : ""}" data-project-id="${A.escAttr(p.id)}" title="${A.escAttr(p.name)}">
        ${A.icon(active ? "folder-open" : "folder")}
        <span class="project-name">${A.esc(p.name)}</span>
        <span class="project-date">${A.esc(A.formatShortDate(p.created_at))}</span>
      </button>`;
    }).join("");
  }

  function treeRowHtml(node, depth, collapsed) {
    const pad = 6 + depth * 15;
    if (node.type === "folder") {
      const isCollapsed = collapsed.has(node.path);
      const selected = P.selectedFolder === node.path && !(E.path && E.path.startsWith(node.path + "/"));
      return `<div class="tree-row${selected ? " selected" : ""}" data-tree-type="folder" data-path="${A.escAttr(node.path)}" style="padding-left:${pad}px" title="${A.escAttr(node.path)}">
        <span class="tree-caret${isCollapsed ? " collapsed" : ""}">${A.icon("chevron-down")}</span>
        <span class="tree-icon folder">${A.icon(isCollapsed ? "folder" : "folder-open")}</span>
        <span class="tree-name">${A.esc(node.name)}</span>
        <span class="tree-actions">
          <button type="button" class="tree-act" data-tree-action="rename" title="Переименовать" aria-label="Переименовать">${A.icon("edit")}</button>
          <button type="button" class="tree-act danger" data-tree-action="delete" title="Удалить" aria-label="Удалить">${A.icon("trash")}</button>
        </span>
      </div>`;
    }
    const vis = fileVisual(node.path);
    const selected = P.selectedPath === node.path;
    return `<div class="tree-row${selected ? " selected" : ""}" data-tree-type="file" data-path="${A.escAttr(node.path)}" style="padding-left:${pad}px" title="${A.escAttr(node.path)}">
      <span class="tree-caret spacer">${A.icon("chevron-right")}</span>
      <span class="tree-icon ${vis.cls}">${A.icon(vis.icon)}</span>
      <span class="tree-name">${A.esc(node.name)}</span>
      <span class="tree-actions">
        <button type="button" class="tree-act" data-tree-action="rename" title="Переименовать" aria-label="Переименовать">${A.icon("edit")}</button>
        <button type="button" class="tree-act danger" data-tree-action="delete" title="Удалить" aria-label="Удалить">${A.icon("trash")}</button>
      </span>
    </div>`;
  }

  function renderTreeRows(nodes, depth, collapsed) {
    let html = "";
    for (const node of nodes || []) {
      html += treeRowHtml(node, depth, collapsed);
      if (node.type === "folder" && !collapsed.has(node.path)) {
        html += renderTreeRows(node.children, depth + 1, collapsed);
      }
    }
    return html;
  }

  function treeHtml() {
    if (!currentProject()) {
      return `<div class="tree-empty">${A.icon("folder")}<div>Проект не выбран.</div><div class="small">Создайте проект, чтобы работать с файлами и запускать Claude Code.</div><button type="button" class="btn btn-primary btn-sm" data-action="new-project">${A.icon("plus")}Новый проект</button></div>`;
    }
    if (!P.tree.length) {
      return `<div class="tree-empty">${A.icon("folder-open")}<div>В проекте пока нет файлов.</div><div class="small">Создайте файл, загрузите материалы с компьютера или сгенерируйте изображение.</div><div class="flex" style="justify-content:center;flex-wrap:wrap"><button type="button" class="btn btn-secondary btn-sm" data-action="new-file">${A.icon("plus")}Новый файл</button><button type="button" class="btn btn-secondary btn-sm" data-action="upload-file">${A.icon("upload")}Загрузить</button></div></div>`;
    }
    return renderTreeRows(P.tree, 0, P.collapsed) + (P.truncated ? '<div class="tree-truncated">Показаны не все файлы: в проекте слишком много элементов.</div>' : "");
  }

  function toolbarHtml() {
    const has = !!currentProject();
    const st = S.status || {};
    const imageAllowed = !!st.supports_images;
    const imageDisabled = !has || !st.configured || P.uploading;
    const disabled = has && !P.uploading ? "" : " disabled";
    return `<button type="button" class="tool-btn" data-toolbar="new-file" title="Создать файл в выбранной папке"${disabled}>${A.icon("plus")}Файл</button>
      <button type="button" class="tool-btn" data-toolbar="new-folder" title="Создать папку"${disabled}>${A.icon("folder")}Папка</button>
      <button type="button" class="tool-btn" data-toolbar="upload" title="Загрузить файлы с компьютера в выбранную папку"${disabled}>${A.icon("upload")}Загрузить</button>
      ${imageAllowed ? `<button type="button" class="tool-btn accent" data-toolbar="image" title="${st.configured ? "Сгенерировать изображение (gpt-image-2)" : "Генерация изображений доступна после указания API-ключа"}"${imageDisabled ? " disabled" : ""}>${A.icon("image")}Картинка</button>` : ""}
      <span class="toolbar-spacer"></span>
      <button type="button" class="tool-btn" data-toolbar="open-folder" title="Открыть папку проекта в Проводнике Windows"${has ? "" : " disabled"}>${A.icon("folder-open")}Проводник</button>
      <button type="button" class="tool-btn" data-toolbar="refresh" title="Обновить список файлов"${has ? "" : " disabled"}>${A.icon("refresh")}</button>
      <button type="button" class="tool-btn" data-toolbar="export" title="Скачать проект одним ZIP-архивом"${has ? "" : " disabled"}>${A.icon("download")}</button>`;
  }

  function renderFilesPanel() {
    const project = currentProject();
    const nameEl = document.getElementById("files-project-name");
    const renameBtn = document.getElementById("rename-project-btn");
    const deleteBtn = document.getElementById("delete-project-btn");
    const toolbar = document.getElementById("file-toolbar");
    const target = document.getElementById("folder-target");
    const tree = document.getElementById("file-tree");
    if (nameEl) nameEl.textContent = project ? project.name : "Нет проекта";
    if (renameBtn) renameBtn.disabled = !project;
    if (deleteBtn) deleteBtn.disabled = !project;
    if (toolbar) toolbar.innerHTML = toolbarHtml();
    if (target) {
      const folder = P.selectedFolder || "";
      target.innerHTML = `${A.icon("folder-open")}<span>Папка:</span><span class="path-text">${folder ? "/" + A.esc(folder) : "корень проекта"}</span>${folder ? '<button type="button" class="key-clear-link" data-action="root-folder" style="margin-left:auto;white-space:nowrap;font-size:11.5px">В корень</button>' : ""}`;
    }
    if (tree) {
      const prevScroll = tree.scrollTop;
      tree.innerHTML = treeHtml();
      tree.scrollTop = prevScroll;
    }
  }

  // -----------------------------------------------------------------------
  // Редактор
  // -----------------------------------------------------------------------
  function resetEditorState() {
    if (E.imageUrl) {
      try { URL.revokeObjectURL(E.imageUrl); } catch (_e) { /* ignore */ }
    }
    Object.assign(E, {
      path: null, content: "", original: "", dirty: false, binary: false, editable: false,
      size: 0, encoding: "", image: false, imageUrl: null, htmlPreview: false, previewNonce: 0,
      loading: false, saving: false,
    });
  }

  function linesCount(text) {
    return String(text || "").split("\n").length;
  }

  function renderLineNumbers(text) {
    const n = linesCount(text);
    let out = "";
    for (let i = 1; i <= n; i++) out += i + (i < n ? "\n" : "");
    return out;
  }

  function editorEmptyHtml() {
    const project = currentProject();
    return `<div class="editor-head idle"><div class="editor-path">${A.icon("file-text")}<span class="crumb">Редактор</span></div></div>
      <div class="editor-empty">
        <div class="editor-empty-icon">${A.icon("file-text")}</div>
        <h3>${project ? "Выберите файл для редактирования" : "Создайте или выберите проект"}</h3>
        <p>${project ? "Нажмите на файл в дереве слева — он откроется здесь. Текст и код можно редактировать, изменения сохраняются по кнопке или Ctrl+S." : "Проекты — это папки на вашем компьютере. Создайте проект, чтобы работать с файлами, изображениями и Claude Code."}</p>
        <div class="shortcut-grid">
          <span><kbd>Ctrl</kbd>+<kbd>S</kbd> сохранить файл</span>
          <span><kbd>Tab</kbd> отступ в редакторе</span>
        </div>
      </div>`;
  }

  function pathHtml(path) {
    const parts = String(path || "").split("/");
    const file = parts.pop();
    const crumbs = parts.map((part) => `<span class="crumb">${A.esc(part)}</span><span class="crumb-sep">/</span>`).join("");
    return `${A.icon("file-text")}${crumbs}<span class="file-name">${A.esc(file)}</span>`;
  }

  function htmlPreviewUrl(nonce) {
    if (!E.path || !currentProject()) return "";
    const token = encodeURIComponent(A.previewToken || "");
    const pid = encodeURIComponent(P.activeId || "");
    const rel = String(E.path || "").split("/").map(encodeURIComponent).join("/");
    const v = nonce === undefined || nonce === null ? (E.previewNonce || 0) : nonce;
    return `/preview/${token}/${pid}/${rel}?v=${encodeURIComponent(String(v))}`;
  }

  function htmlModeTabsHtml(preview) {
    return `<div class="editor-mode-tabs" role="tablist" aria-label="Режим просмотра HTML">
      <button type="button" class="editor-mode-tab${preview ? "" : " active"}" id="html-code-tab" data-editor-action="mode-code" role="tab" aria-selected="${preview ? "false" : "true"}" title="Редактировать HTML-код">${A.icon("file-text")}Код</button>
      <button type="button" class="editor-mode-tab${preview ? " active" : ""}" id="html-preview-tab" data-editor-action="mode-preview" role="tab" aria-selected="${preview ? "true" : "false"}" title="Показать HTML-страницу в предпросмотре">${A.icon("eye")}Предпросмотр</button>
    </div>`;
  }

  function renderEditor() {
    const panel = document.getElementById("editor-panel");
    if (!panel) return;
    if (E.loading) {
      panel.innerHTML = `<div class="editor-head idle"><div class="editor-path">${A.icon("file-text")}<span class="crumb">${A.esc(E.path || "Редактор")}</span></div></div>
        <div class="editor-message"><span class="spinner"></span><p>Открываем файл…</p></div>`;
      return;
    }
    if (!E.path) {
      panel.innerHTML = editorEmptyHtml();
      return;
    }
    const dirtyBadge = E.dirty ? '<span class="dirty-badge" id="dirty-badge">не сохранено</span>' : '<span id="dirty-badge"></span>';
    const head = (actions, idle) => `<div class="editor-head${idle ? " idle" : ""}">
      <div class="editor-path">${pathHtml(E.path)}</div>
      <div class="editor-actions">${actions}</div>
    </div>`;

    if (E.image) {
      if (!E.imageUrl) {
        panel.innerHTML = head(`<button type="button" class="icon-btn sm" data-editor-action="download" title="Скачать файл">${A.icon("download")}</button>`) +
          `<div class="editor-message"><span class="spinner"></span><p>Загружаем изображение…</p></div>`;
        return;
      }
      panel.innerHTML = head(`<button type="button" class="icon-btn sm" data-editor-action="download" title="Скачать файл">${A.icon("download")}</button>`) +
        `<div class="image-preview"><img src="${A.escAttr(E.imageUrl)}" alt="${A.escAttr(baseName(E.path))}"></div>
         <div class="editor-status"><span>Изображение</span><span>${A.esc(A.fmtBytes(E.size))}</span><span class="spacer"></span><button type="button" class="msg-copy" data-editor-action="download">${A.icon("download")}<span>Скачать</span></button></div>`;
      bindEditorStaticActions(panel);
      return;
    }

    if (E.binary || !E.editable) {
      panel.innerHTML = head(`<button type="button" class="icon-btn sm" data-editor-action="download" title="Скачать файл">${A.icon("download")}</button>`) +
        `<div class="editor-message">
          <div class="big-icon">${A.icon("file")}</div>
          <h3>Бинарный файл</h3>
          <p>Этот файл нельзя редактировать как текст. Скачайте его и откройте подходящей программой.</p>
          <button type="button" class="btn btn-secondary btn-sm" data-editor-action="download">${A.icon("download")}Скачать файл (${A.esc(A.fmtBytes(E.size))})</button>
        </div>
        <div class="editor-status"><span>Размер: ${A.esc(A.fmtBytes(E.size))}</span><span class="spacer"></span><span class="mono">${A.esc(E.path)}</span></div>`;
      bindEditorStaticActions(panel);
      return;
    }

    const html = isHtmlPath(E.path);
    if (html && E.htmlPreview) {
      const url = htmlPreviewUrl();
      panel.innerHTML = head(`
          ${htmlModeTabsHtml(true)}
          <a class="icon-btn sm" id="html-preview-open" href="${A.escAttr(url)}" target="_blank" rel="noopener noreferrer" title="Открыть предпросмотр в новой вкладке" aria-label="Открыть предпросмотр в новой вкладке">${A.icon("external")}</a>
          <button type="button" class="icon-btn sm" data-editor-action="download" title="Скачать файл" aria-label="Скачать файл">${A.icon("download")}</button>
        `) +
        `<div class="html-preview">
          <iframe class="html-preview-frame" id="html-preview-frame" title="Предпросмотр ${A.escAttr(baseName(E.path))}" src="${A.escAttr(url)}" sandbox="allow-scripts allow-forms allow-modals allow-popups allow-downloads" referrerpolicy="no-referrer"></iframe>
        </div>
        <div class="editor-status">
          <span>Предпросмотр HTML</span>
          <span>Файл сохранён</span>
          <span class="spacer"></span>
          <span>CSS, скрипты и картинки подгружаются из папки проекта</span>
        </div>`;
      bindEditorStaticActions(panel);
      return;
    }

    panel.innerHTML = head(`
        ${html ? htmlModeTabsHtml(false) : ""}
        ${dirtyBadge}
        <button type="button" class="btn btn-primary btn-sm" id="save-file-btn" title="Сохранить файл (Ctrl+S)" disabled>${A.icon("save")}Сохранить</button>
        <button type="button" class="icon-btn sm" data-editor-action="download" title="Скачать файл" aria-label="Скачать файл">${A.icon("download")}</button>
      `) +
      `<div class="editor-body">
        <div class="editor-scroll">
          <div class="line-numbers" id="line-numbers" aria-hidden="true"></div>
          <textarea class="code-textarea" id="code-editor" spellcheck="false" wrap="off" autocomplete="off" autocapitalize="off" aria-label="Редактор файла"></textarea>
        </div>
      </div>
      <div class="editor-status">
        <span id="editor-lines"></span>
        <span id="editor-chars"></span>
        <span>UTF-8</span>
        <span id="editor-cursor"></span>
        <span class="spacer"></span>
        <span>${html ? "Ctrl+S — сохранить · «Предпросмотр» покажет HTML-страницу" : "Ctrl+S — сохранить"}</span>
      </div>`;
    bindEditorStaticActions(panel);
    bindEditor();
  }

  async function switchHtmlPreview(preview) {
    if (!isHtmlPath(E.path) || E.loading) return;
    if (preview) {
      if (E.dirty) {
        await saveCurrentFile(true);
        if (E.dirty) return;
      }
      E.htmlPreview = true;
      E.previewNonce = (E.previewNonce || 0) + 1;
    } else {
      E.htmlPreview = false;
    }
    renderEditor();
  }

  function bindEditorStaticActions(panel) {
    panel.querySelectorAll("[data-editor-action='download']").forEach((btn) => {
      btn.addEventListener("click", downloadCurrentFile);
    });
    panel.querySelectorAll("[data-editor-action='mode-code']").forEach((btn) => {
      btn.addEventListener("click", () => { if (E.htmlPreview) switchHtmlPreview(false); });
    });
    panel.querySelectorAll("[data-editor-action='mode-preview']").forEach((btn) => {
      btn.addEventListener("click", () => {
        if (E.htmlPreview) {
          E.previewNonce = (E.previewNonce || 0) + 1;
          renderEditor();
        } else {
          switchHtmlPreview(true);
        }
      });
    });
  }

  function updateEditorMetrics(ta) {
    const value = ta.value;
    const linesEl = document.getElementById("line-numbers");
    const countEl = document.getElementById("editor-lines");
    const charsEl = document.getElementById("editor-chars");
    if (linesEl) linesEl.textContent = renderLineNumbers(value);
    if (countEl) countEl.textContent = `Строк: ${A.fmtNum(linesCount(value))}`;
    if (charsEl) charsEl.textContent = `Символов: ${A.fmtNum(value.length)}`;
  }

  function updateCursorInfo(ta) {
    const cursorEl = document.getElementById("editor-cursor");
    if (!cursorEl) return;
    const pos = ta.selectionStart || 0;
    const before = ta.value.slice(0, pos);
    const lines = before.split("\n");
    cursorEl.textContent = `Строка ${lines.length}, столбец ${lines[lines.length - 1].length + 1}`;
  }

  function updateDirtyUi() {
    const slot = document.getElementById("dirty-badge");
    if (slot) slot.outerHTML = E.dirty ? '<span class="dirty-badge" id="dirty-badge">не сохранено</span>' : '<span id="dirty-badge"></span>';
    const saveBtn = document.getElementById("save-file-btn");
    if (saveBtn) saveBtn.disabled = !E.dirty || E.saving;
  }

  function bindEditor() {
    const ta = document.getElementById("code-editor");
    if (!ta) return;
    ta.value = E.content;
    const syncScroll = () => {
      const linesEl = document.getElementById("line-numbers");
      if (linesEl) linesEl.scrollTop = ta.scrollTop;
    };
    const refreshAll = () => {
      updateEditorMetrics(ta);
      updateCursorInfo(ta);
      syncScroll();
    };
    refreshAll();
    ta.addEventListener("input", () => {
      E.content = ta.value;
      const wasDirty = E.dirty;
      E.dirty = E.content !== E.original;
      if (wasDirty !== E.dirty) updateDirtyUi();
      refreshAll();
    });
    ta.addEventListener("scroll", syncScroll);
    ta.addEventListener("click", () => updateCursorInfo(ta));
    ta.addEventListener("keyup", () => updateCursorInfo(ta));
    ta.addEventListener("keydown", (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
        e.preventDefault();
        saveCurrentFile();
        return;
      }
      if (e.key === "Tab") {
        e.preventDefault();
        const start = ta.selectionStart;
        const end = ta.selectionEnd;
        const value = ta.value;
        if (e.shiftKey) {
          // Убрать до двух пробелов перед курсором
          const lineStart = value.lastIndexOf("\n", start - 1) + 1;
          const prefix = value.slice(lineStart, start);
          const remove = prefix.endsWith("  ") ? 2 : prefix.endsWith(" ") || prefix.endsWith("\t") ? 1 : 0;
          if (remove) {
            ta.value = value.slice(0, start - remove) + value.slice(start);
            ta.selectionStart = ta.selectionEnd = start - remove;
            ta.dispatchEvent(new Event("input"));
          }
          return;
        }
        const insert = "  ";
        ta.value = value.slice(0, start) + insert + value.slice(end);
        ta.selectionStart = ta.selectionEnd = start + insert.length;
        ta.dispatchEvent(new Event("input"));
      }
    });
    const saveBtn = document.getElementById("save-file-btn");
    if (saveBtn) saveBtn.addEventListener("click", () => saveCurrentFile());
    setTimeout(() => { try { ta.focus({ preventScroll: true }); } catch (_e) { /* ignore */ } }, 20);
  }

  async function saveCurrentFile(silent = false) {
    if (!E.path || E.loading || E.saving || E.image || !E.editable) return;
    if (!E.dirty) {
      if (!silent) A.toast("Изменений нет — файл уже сохранён.", "info", 2200);
      return;
    }
    const projectId = P.activeId;
    const path = E.path;
    const content = E.content;
    E.saving = true;
    updateDirtyUi();
    try {
      const res = await A.api(`/api/projects/${encodeURIComponent(projectId)}/file`, { method: "PUT", body: { path, content } });
      if (P.activeId === projectId && E.path === path) {
        E.original = content;
        E.dirty = E.content !== E.original;
        E.size = res.size;
        if (!E.dirty) A.toast("Файл сохранён.", "success", 2000);
      }
      updateFileSizeInTree(P.tree, path, res.size);
    } catch (err) {
      A.toast(A.errorMessage(err), "error");
    } finally {
      E.saving = false;
      updateDirtyUi();
    }
  }

  async function guardUnsaved() {
    if (!E.dirty) return true;
    const ok = await A.confirmModal({
      title: "Несохранённые изменения",
      icon: "alert-triangle",
      iconClass: "warn",
      html: `<p>Файл <strong>«${A.esc(baseName(E.path))}»</strong> изменён, но не сохранён. Если продолжить, изменения будут потеряны.</p>`,
      confirmText: "Продолжить без сохранения",
      cancelText: "Остаться",
      danger: true,
    });
    if (!ok) return false;
    E.dirty = false;
    return true;
  }

  function discardChanges() {
    E.dirty = false;
    E.content = E.original;
  }

  // -----------------------------------------------------------------------
  // Открытие файлов и изображений
  // -----------------------------------------------------------------------
  async function loadImagePreview(projectId, path) {
    try {
      const blob = await A.api(`/api/projects/${encodeURIComponent(projectId)}/file?path=${encodeURIComponent(path)}&download=1`, { responseType: "blob" });
      if (P.activeId !== projectId || E.path !== path || !E.image) return;
      if (E.imageUrl) { try { URL.revokeObjectURL(E.imageUrl); } catch (_e) { /* ignore */ } }
      E.imageUrl = URL.createObjectURL(blob);
      renderEditor();
    } catch (err) {
      if (P.activeId === projectId && E.path === path) {
        E.image = false;
        E.binary = true;
        renderEditor();
        A.toast(`Не удалось открыть изображение: ${A.errorMessage(err)}`, "error");
      }
    }
  }

  async function openFile(path) {
    if (!currentProject()) return;
    if (E.loading && E.path === path) return;
    if (E.path === path && !E.loading) {
      P.selectedPath = path;
      P.selectedFolder = parentDir(path);
      renderFilesPanel();
      return;
    }
    if (!(await guardUnsaved())) return;
    const projectId = P.activeId;
    resetEditorState();
    E.path = path;
    E.loading = true;
    P.selectedPath = path;
    P.selectedFolder = parentDir(path);
    renderFilesPanel();
    renderEditor();
    try {
      const data = await A.api(`/api/projects/${encodeURIComponent(projectId)}/file?path=${encodeURIComponent(path)}`);
      if (P.activeId !== projectId || E.path !== path) return;
      E.loading = false;
      E.path = data.path || path;
      E.editable = !!data.editable;
      E.binary = !!data.binary;
      E.size = data.size || 0;
      E.encoding = data.encoding || "utf-8";
      E.content = E.editable ? (data.content || "") : "";
      E.original = E.content;
      E.dirty = false;
      E.image = E.binary && isImagePath(E.path);
      renderEditor();
      if (E.image) loadImagePreview(projectId, E.path);
    } catch (err) {
      if (P.activeId !== projectId || E.path !== path) return;
      resetEditorState();
      P.selectedPath = null;
      renderFilesPanel();
      renderEditor();
      A.toast(A.errorMessage(err), "error");
    }
  }

  async function downloadCurrentFile() {
    if (!E.path || !currentProject()) return;
    try {
      const blob = await A.api(`/api/projects/${encodeURIComponent(P.activeId)}/file?path=${encodeURIComponent(E.path)}&download=1`, { responseType: "blob" });
      A.downloadBlob(blob, baseName(E.path));
    } catch (err) {
      A.toast(A.errorMessage(err), "error");
    }
  }

  // -----------------------------------------------------------------------
  // Загрузка данных проекта
  // -----------------------------------------------------------------------
  async function refreshTree(opts = {}) {
    const projectId = P.activeId;
    if (!projectId) {
      P.tree = [];
      P.treeInfo = {};
      P.truncated = false;
      if (!opts.silent) renderFilesPanel();
      return;
    }
    const seq = P.loadSeq;
    try {
      const res = await A.api(`/api/projects/${encodeURIComponent(projectId)}/files`);
      if (P.activeId !== projectId || P.loadSeq !== seq) return;
      P.tree = res.tree || [];
      P.truncated = !!res.truncated;
      P.treeInfo = { files: res.files || 0, folders: res.folders || 0, size: res.size || 0 };
      const folders = collectFolders(P.tree, new Set());
      if (P.selectedFolder && !folders.has(P.selectedFolder)) P.selectedFolder = "";
      if (E.path && !findNode(P.tree, E.path)) {
        resetEditorState();
        P.selectedPath = null;
        renderEditor();
      } else if (P.selectedPath && !findNode(P.tree, P.selectedPath)) {
        P.selectedPath = null;
      }
      renderFilesPanel();
    } catch (err) {
      if (!opts.silent) A.toast(A.errorMessage(err), "error");
    }
  }

  async function selectProject(id) {
    if (P.activeId === id) return;
    if (!(await guardUnsaved())) return;
    P.activeId = id;
    P.selectedPath = null;
    P.selectedFolder = "";
    P.collapsed = new Set();
    P.tree = [];
    P.truncated = false;
    P.loadSeq++;
    resetEditorState();
    renderProjectsList();
    renderFilesPanel();
    renderEditor();
    await refreshTree();
  }

  async function reloadProjects(preferredId, seq) {
    const mySeq = P.loadSeq;
    const res = await A.api("/api/projects");
    if (P.loadSeq !== mySeq || !isCurrent(seq)) return;
    S.projects = res.projects || [];
    let target = preferredId && S.projects.some((p) => p.id === preferredId) ? preferredId : null;
    if (!target && P.activeId && S.projects.some((p) => p.id === P.activeId)) target = P.activeId;
    if (!target && S.projects.length) target = S.projects[0].id;
    P.activeId = target || null;
    if (P.activeId) {
      await refreshTree();
    } else {
      P.tree = [];
      P.truncated = false;
      renderProjectsList();
      renderFilesPanel();
    }
  }

  // -----------------------------------------------------------------------
  // Действия с проектами
  // -----------------------------------------------------------------------
  async function createProject() {
    if (!(await guardUnsaved())) return;
    const name = await A.promptModal({
      title: "Новый проект",
      label: "Название проекта",
      placeholder: "Например: Лабораторная работа №1",
      hint: "Для проекта будет создана отдельная папка на этом компьютере.",
      icon: "folder",
      confirmText: "Создать проект",
      validate: (raw) => {
        const v = raw.trim();
        if (!v) return "Введите название проекта.";
        if (v.length > 80) return "Название слишком длинное (максимум 80 символов).";
        if (/[<>:"|?*]/.test(v)) return "Название содержит недопустимые символы: < > : \" | ? *";
        return "";
      },
    });
    if (name === null) return;
    try {
      const res = await A.api("/api/projects", { method: "POST", body: { name } });
      S.projects.push(res.project);
      P.loadSeq++;
      resetEditorState();
      P.activeId = res.project.id;
      P.selectedFolder = "";
      P.selectedPath = null;
      P.collapsed = new Set();
      P.tree = [];
      P.truncated = false;
      renderProjectsList();
      renderFilesPanel();
      renderEditor();
      await refreshTree();
      A.toast(`Проект «${res.project.name}» создан.`, "success", 2800);
    } catch (err) {
      A.toast(A.errorMessage(err), "error", 5200);
    }
  }

  async function renameProject() {
    const project = currentProject();
    if (!project) return;
    const name = await A.promptModal({
      title: "Переименовать проект",
      label: "Название проекта",
      value: project.name,
      icon: "edit",
      confirmText: "Сохранить",
      validate: (raw) => {
        const v = raw.trim();
        if (!v) return "Введите название проекта.";
        if (v.length > 80) return "Название слишком длинное (максимум 80 символов).";
        if (/[<>:"|?*]/.test(v)) return "Название содержит недопустимые символы: < > : \" | ? *";
        return "";
      },
    });
    if (name === null || name === project.name) return;
    try {
      const res = await A.api(`/api/projects/${encodeURIComponent(project.id)}`, { method: "PATCH", body: { name } });
      S.projects = S.projects.map((p) => (p.id === project.id ? res.project : p));
      renderProjectsList();
      renderFilesPanel();
      A.toast("Проект переименован.", "success", 2400);
    } catch (err) {
      A.toast(A.errorMessage(err), "error", 5200);
    }
  }

  async function deleteProject() {
    const project = currentProject();
    if (!project) return;
    const ok = await A.confirmModal({
      title: "Удалить проект?",
      icon: "trash",
      iconClass: "danger",
      html: `<p>Проект <strong>«${A.esc(project.name)}»</strong> и все его файлы будут удалены с компьютера без возможности восстановления.</p>`,
      confirmText: "Удалить проект",
      cancelText: "Отмена",
      danger: true,
    });
    if (!ok) return;
    try {
      await A.api(`/api/projects/${encodeURIComponent(project.id)}`, { method: "DELETE" });
      S.projects = S.projects.filter((p) => p.id !== project.id);
      if (P.activeId === project.id) {
        P.loadSeq++;
        resetEditorState();
        P.activeId = S.projects.length ? S.projects[0].id : null;
        P.selectedFolder = "";
        P.selectedPath = null;
        P.collapsed = new Set();
        P.tree = [];
        P.truncated = false;
        E.dirty = false;
        renderProjectsList();
        renderFilesPanel();
        renderEditor();
        if (P.activeId) await refreshTree();
      } else {
        renderProjectsList();
      }
      A.toast("Проект удалён.", "success", 2600);
    } catch (err) {
      A.toast(A.errorMessage(err), "error", 5200);
    }
  }

  // -----------------------------------------------------------------------
  // Действия с файлами
  // -----------------------------------------------------------------------
  function targetDir() {
    return P.selectedFolder || "";
  }

  function joinTarget(raw) {
    return joinPath(targetDir(), String(raw || "").trim().replace(/\\/g, "/").replace(/^\/+/, ""));
  }

  async function newFile() {
    const project = currentProject();
    if (!project) return;
    const dir = targetDir();
    const value = await A.promptModal({
      title: "Новый файл",
      label: "Имя файла",
      placeholder: "main.py или notes/ideas.md",
      hint: `Файл будет создан в папке: <code>${dir ? "/" + A.esc(dir) : "корень проекта"}</code>. Можно сразу указать вложенный путь.`,
      icon: "file-text",
      confirmText: "Создать файл",
      validate: (raw) => {
        const v = raw.trim();
        if (!v) return "Введите имя файла.";
        if (/[<>:"|?*]/.test(v)) return "Имя содержит недопустимые символы: < > : \" | ? *";
        if (v.split("/").some((p) => p === "..")) return "Переход по «..» запрещён.";
        return "";
      },
    });
    if (value === null) return;
    try {
      const rel = joinTarget(value);
      const res = await A.api(`/api/projects/${encodeURIComponent(project.id)}/file`, { method: "POST", body: { path: rel, content: "" } });
      await refreshTree();
      await openFile(res.path);
      A.toast(`Файл «${baseName(res.path)}» создан.`, "success", 2400);
      const ta = document.getElementById("code-editor");
      if (ta) ta.focus();
    } catch (err) {
      A.toast(A.errorMessage(err), "error", 5200);
    }
  }

  async function newFolder() {
    const project = currentProject();
    if (!project) return;
    const dir = targetDir();
    const value = await A.promptModal({
      title: "Новая папка",
      label: "Имя папки",
      placeholder: "например, images",
      hint: `Папка будет создана в: <code>${dir ? "/" + A.esc(dir) : "корень проекта"}</code>.`,
      icon: "folder",
      confirmText: "Создать папку",
      validate: (raw) => {
        const v = raw.trim();
        if (!v) return "Введите имя папки.";
        if (/[<>:"|?*]/.test(v)) return "Имя содержит недопустимые символы: < > : \" | ? *";
        if (v.split("/").some((p) => p === "..")) return "Переход по «..» запрещён.";
        return "";
      },
    });
    if (value === null) return;
    try {
      const rel = joinTarget(value);
      const res = await A.api(`/api/projects/${encodeURIComponent(project.id)}/folder`, { method: "POST", body: { path: rel } });
      P.selectedFolder = res.path;
      P.collapsed.delete(res.path);
      await refreshTree();
      A.toast(`Папка «${baseName(res.path)}» создана.`, "success", 2400);
    } catch (err) {
      A.toast(A.errorMessage(err), "error", 5200);
    }
  }

  async function renameItem(path, type) {
    if (!currentProject()) return;
    const value = await A.promptModal({
      title: type === "folder" ? "Переименовать папку" : "Переименовать файл",
      label: "Новый путь",
      value: path,
      hint: "Можно изменить имя или указать другой путь внутри проекта (папка назначения должна существовать).",
      icon: "edit",
      confirmText: "Переименовать",
      validate: (raw) => {
        const v = raw.trim();
        if (!v) return "Введите новое имя.";
        if (/[<>:"|?*]/.test(v)) return "Путь содержит недопустимые символы: < > : \" | ? *";
        if (v.split("/").some((p) => p === "..")) return "Переход по «..» запрещён.";
        if (v === path) return "Новое имя совпадает с текущим.";
        return "";
      },
    });
    if (value === null) return;
    const to = value.replace(/\\/g, "/").replace(/^\/+/, "");
    if (to === path) return;
    try {
      const res = await A.api(`/api/projects/${encodeURIComponent(P.activeId)}/rename`, { method: "POST", body: { from: path, to } });
      const oldPath = res.from;
      const newPath = res.to;
      const remap = (p) => p === oldPath ? newPath : (p && p.startsWith(oldPath + "/") ? newPath + p.slice(oldPath.length) : p);
      if (E.path) E.path = remap(E.path);
      if (P.selectedPath) P.selectedPath = remap(P.selectedPath);
      if (P.selectedFolder) P.selectedFolder = remap(P.selectedFolder);
      // Пересобираем множество свёрнутых папок с новыми путями
      const newCollapsed = new Set();
      P.collapsed.forEach((p) => newCollapsed.add(remap(p)));
      P.collapsed = newCollapsed;
      await refreshTree();
      renderEditor();
      A.toast("Переименовано.", "success", 2200);
    } catch (err) {
      A.toast(A.errorMessage(err), "error", 5200);
    }
  }

  async function deleteItem(path, type) {
    if (!currentProject()) return;
    const ok = await A.confirmModal({
      title: type === "folder" ? "Удалить папку?" : "Удалить файл?",
      icon: "trash",
      iconClass: "danger",
      html: type === "folder"
        ? `<p>Папка <strong>«${A.esc(path)}»</strong> и всё её содержимое будут удалены без возможности восстановления.</p>`
        : `<p>Файл <strong>«${A.esc(path)}»</strong> будет удалён с компьютера без возможности восстановления.</p>`,
      confirmText: "Удалить",
      cancelText: "Отмена",
      danger: true,
    });
    if (!ok) return;
    try {
      await A.api(`/api/projects/${encodeURIComponent(P.activeId)}/file?path=${encodeURIComponent(path)}`, { method: "DELETE" });
      const affectsEditor = E.path && (E.path === path || E.path.startsWith(path + "/"));
      if (affectsEditor) {
        resetEditorState();
        P.selectedPath = null;
      }
      if (P.selectedFolder && (P.selectedFolder === path || P.selectedFolder.startsWith(path + "/"))) {
        P.selectedFolder = parentDir(path);
      }
      await refreshTree();
      renderEditor();
      A.toast("Удалено.", "success", 2200);
    } catch (err) {
      A.toast(A.errorMessage(err), "error", 5200);
    }
  }

  async function uploadFiles(fileList) {
    const project = currentProject();
    if (!project || !fileList || !fileList.length) return;
    if (P.uploading) return;
    if (E.dirty) {
      const ok = await guardUnsaved();
      if (!ok) return;
    }
    P.uploading = true;
    renderFilesPanel();
    const dir = targetDir();
    const files = Array.from(fileList);
    let done = 0;
    const errors = [];
    let firstUploaded = null;
    for (const file of files) {
      if (file.size > 25 * 1024 * 1024) {
        errors.push(`«${file.name}» больше 25 МБ`);
        continue;
      }
      try {
        const rel = joinPath(dir, file.name);
        const res = await A.api(`/api/projects/${encodeURIComponent(project.id)}/upload?path=${encodeURIComponent(rel)}`, {
          method: "PUT",
          rawBody: file,
          contentType: file.type || "application/octet-stream",
        });
        done++;
        if (!firstUploaded) firstUploaded = res.path;
        if (file.size > 0 && file.size <= 2 * 1024 * 1024 && /\.(png|jpe?g|gif|webp|bmp|svg|ico)$/i.test(file.name)) {
          // изображение откроем после завершения загрузки
        }
      } catch (err) {
        errors.push(`«${file.name}»: ${A.errorMessage(err)}`);
      }
    }
    P.uploading = false;
    await refreshTree();
    if (done > 0) {
      A.toast(`Загружено файлов: ${done}.`, "success", 2800);
      if (firstUploaded) {
        if (E.dirty) {
          // не открываем автоматически поверх несохранённого файла
        } else {
          await openFile(firstUploaded);
        }
      }
    }
    if (errors.length) {
      A.toast(`Не удалось загрузить: ${errors.slice(0, 2).join("; ")}${errors.length > 2 ? " и ещё " + (errors.length - 2) : ""}`, "error", 7000);
    }
  }

  async function openProjectFolder() {
    const project = currentProject();
    if (!project) return;
    try {
      const res = await A.api(`/api/projects/${encodeURIComponent(project.id)}/open-folder`, { method: "POST", body: {} });
      if (res && res.opened === false) {
        A.toast(`Папка проекта «${project.name}» готова (открытие Проводника отключено в тестовом режиме).`, "info", 3600);
      } else {
        A.toast(`Папка проекта «${project.name}» открыта в Проводнике.`, "success", 3200);
      }
    } catch (err) {
      A.toast(A.errorMessage(err), "error", 5200);
    }
  }

  async function exportProjectZip() {
    const project = currentProject();
    if (!project) return;
    try {
      const blob = await A.api(`/api/projects/${encodeURIComponent(project.id)}/export`, { responseType: "blob" });
      const safe = String(project.name || "project").replace(/[\\/:*?"<>|]+/g, "_").trim() || "project";
      A.downloadBlob(blob, `${safe}.zip`);
      A.toast("Архив проекта скачан.", "success", 2800);
    } catch (err) {
      A.toast(A.errorMessage(err), "error", 5200);
    }
  }

  // -----------------------------------------------------------------------
  // Генерация изображений
  // -----------------------------------------------------------------------
  function timestampName() {
    const d = new Date();
    const p = (n) => String(n).padStart(2, "0");
    return `image-${d.getFullYear()}${p(d.getMonth() + 1)}${p(d.getDate())}-${p(d.getHours())}${p(d.getMinutes())}${p(d.getSeconds())}.png`;
  }

  function openImageModal() {
    const project = currentProject();
    const st = S.status || {};
    if (!project) return;
    if (!st.supports_images) {
      A.toast("Генерация изображений доступна в режиме Vopros API.", "info");
      return;
    }
    if (!st.configured) {
      A.toast("Сначала укажите API-ключ в настройках.", "warning");
      return;
    }
    const dir = targetDir();
    const sizes = [["1024x1024", "1024 × 1024 — квадрат"], ["1536x1024", "1536 × 1024 — горизонтальное"], ["1024x1536", "1024 × 1536 — вертикальное"]];
    const qualities = [["low", "Низкое — быстрее и дешевле"], ["medium", "Среднее — баланс качества и цены"], ["high", "Высокое — максимум деталей"], ["auto", "Авто — выбирает модель"]];
    const body = `
      <p class="small muted" style="margin-bottom:14px">Модель <code>gpt-image-2</code> создаст изображение по описанию и сохранит его в проект.</p>
      <div class="field">
        <label class="label" for="img-prompt">Что нарисовать</label>
        <textarea class="textarea" id="img-prompt" rows="4" placeholder="Например: кот в космическом шлеме, акварель, мягкий свет"></textarea>
      </div>
      <div class="image-form-grid">
        <div class="field">
          <label class="label" for="img-size">Размер</label>
          <select class="select" id="img-size">${sizes.map(([v, l]) => `<option value="${v}">${A.esc(l)}</option>`).join("")}</select>
        </div>
        <div class="field">
          <label class="label" for="img-quality">Качество</label>
          <select class="select" id="img-quality">${qualities.map(([v, l]) => `<option value="${v}"${v === "medium" ? " selected" : ""}>${A.esc(l)}</option>`).join("")}</select>
        </div>
      </div>
      <div class="field">
        <label class="label" for="img-filename">Имя файла</label>
        <input class="input" id="img-filename" type="text" value="${A.escAttr(timestampName())}" autocomplete="off" spellcheck="false">
        <div class="hint">Папка сохранения: <code>${dir ? "/" + A.esc(dir) : "корень проекта"}</code>. Расширение подстроится под формат ответа.</div>
      </div>
      <div class="image-preview-box">Генерация обычно занимает 10–60 секунд и может длиться до 5 минут. Стоимость зависит от размера и качества; после завершения мы покажем списание и остаток баланса, если шлюз их прислал.</div>
      <div class="modal-error" id="img-error"></div>`;
    const footer = `<button type="button" class="btn btn-ghost" data-modal-close>Отмена</button>
      <button type="button" class="btn btn-primary" id="img-submit">${A.icon("sparkles")}Сгенерировать</button>`;
    let refs = null;
    A.openModal({
      title: "Сгенерировать изображение",
      size: "lg",
      body,
      footer,
      onMount: ({ modal, close }) => {
        refs = {
          modal, close,
          prompt: modal.querySelector("#img-prompt"),
          size: modal.querySelector("#img-size"),
          quality: modal.querySelector("#img-quality"),
          filename: modal.querySelector("#img-filename"),
          error: modal.querySelector("#img-error"),
          submit: modal.querySelector("#img-submit"),
        };
      },
    });
    if (!refs) return;
    const submit = async () => {
      if (!refs || refs.submit.disabled) return;
      const prompt = refs.prompt.value.trim();
      const filename = refs.filename.value.trim();
      refs.error.textContent = "";
      if (!prompt) { refs.error.textContent = "Опишите изображение, которое нужно сгенерировать."; refs.prompt.focus(); return; }
      if (!filename) { refs.error.textContent = "Укажите имя файла."; refs.filename.focus(); return; }
      if (/[<>:"|?*]/.test(filename) || filename.split(/[\\/]/).some((p) => p === "..")) {
        refs.error.textContent = "Имя файла содержит недопустимые символы.";
        refs.filename.focus();
        return;
      }
      const projectId = P.activeId;
      refs.submit.disabled = true;
      refs.submit.innerHTML = '<span class="spinner" style="width:15px;height:15px;border-width:2px"></span>Генерирую…';
      const path = joinPath(dir, filename.replace(/\\/g, "/"));
      try {
        const res = await A.api(`/api/projects/${encodeURIComponent(projectId)}/generate-image`, {
          method: "POST",
          body: { prompt, size: refs.size.value, quality: refs.quality.value, path },
        });
        refs.close();
        if (P.activeId === projectId) {
          P.selectedFolder = parentDir(res.path);
          await refreshTree();
          if (!E.dirty) await openFile(res.path);
        }
        let msg = `Изображение сохранено: ${res.path}`;
        if (res.cost_usd !== null && res.cost_usd !== undefined) msg += ` · списано ≈ ${A.fmtUsd(res.cost_usd)}`;
        if (res.balance_usd !== null && res.balance_usd !== undefined) msg += ` · баланс ${A.fmtUsd(res.balance_usd)}`;
        A.toast(msg, "success", 6500);
      } catch (err) {
        if (refs.error) refs.error.textContent = A.errorMessage(err);
        if (refs.submit) {
          refs.submit.disabled = false;
          refs.submit.innerHTML = `${A.icon("sparkles")}Сгенерировать`;
        }
      }
    };
    refs.submit.addEventListener("click", submit);
    refs.prompt.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); submit(); }
    });
  }

  // -----------------------------------------------------------------------
  // Каркас представления
  // -----------------------------------------------------------------------
  function shellHtml() {
    return `<div class="projects-layout" id="projects-layout">
      <aside class="panel card projects-panel" aria-label="Проекты">
        <div class="panel-head">
          <div class="panel-title">${A.icon("folder")}<span class="panel-title-text">Мои проекты</span></div>
          <button type="button" class="icon-btn sm" id="new-project-btn" title="Создать проект" aria-label="Создать проект">${A.icon("plus")}</button>
        </div>
        <div class="panel-body" id="projects-list"></div>
        <div class="projects-hint">Каждый проект — отдельная папка на этом компьютере. Внутри доступны файлы, редактор и генерация изображений.</div>
      </aside>
      <section class="panel card files-panel" aria-label="Файлы проекта">
        <div class="file-title-row">
          <div class="project-label">${A.icon("folder-open")}<span class="ellipsis" id="files-project-name">Файлы</span></div>
          <div class="file-title-actions">
            <button type="button" class="icon-btn sm" id="rename-project-btn" title="Переименовать проект" aria-label="Переименовать проект">${A.icon("edit")}</button>
            <button type="button" class="icon-btn sm danger" id="delete-project-btn" title="Удалить проект" aria-label="Удалить проект">${A.icon("trash")}</button>
          </div>
        </div>
        <div class="file-toolbar" id="file-toolbar"></div>
        <div class="folder-target" id="folder-target"></div>
        <div class="tree" id="file-tree"></div>
      </section>
      <section class="panel card editor-panel" id="editor-panel" aria-label="Редактор"></section>
    </div>
    <input type="file" id="file-upload-input" multiple class="hidden" aria-hidden="true" tabindex="-1">`;
  }

  function bindShell(seq) {
    const view = document.getElementById("view");
    if (!view) return;
    const newBtn = document.getElementById("new-project-btn");
    if (newBtn) newBtn.addEventListener("click", createProject);
    const renameBtn = document.getElementById("rename-project-btn");
    if (renameBtn) renameBtn.addEventListener("click", renameProject);
    const delBtn = document.getElementById("delete-project-btn");
    if (delBtn) delBtn.addEventListener("click", deleteProject);

    const list = document.getElementById("projects-list");
    if (list) list.addEventListener("click", (e) => {
      const item = e.target.closest(".project-item");
      if (item) selectProject(item.dataset.projectId);
    });

    const toolbar = document.getElementById("file-toolbar");
    if (toolbar) toolbar.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-toolbar]");
      if (!btn || btn.disabled) return;
      const action = btn.dataset.toolbar;
      if (action === "new-file") newFile();
      else if (action === "new-folder") newFolder();
      else if (action === "upload") {
        const input = document.getElementById("file-upload-input");
        if (input) { input.value = ""; input.click(); }
      } else if (action === "image") openImageModal();
      else if (action === "open-folder") openProjectFolder();
      else if (action === "refresh") refreshTree();
      else if (action === "export") exportProjectZip();
    });

    const target = document.getElementById("folder-target");
    if (target) target.addEventListener("click", (e) => {
      if (e.target.closest("[data-action='root-folder']")) {
        P.selectedFolder = "";
        renderFilesPanel();
      }
    });

    const tree = document.getElementById("file-tree");
    if (tree) tree.addEventListener("click", (e) => {
      const actionBtn = e.target.closest("[data-action]");
      if (actionBtn) {
        const action = actionBtn.dataset.action;
        if (action === "new-project") createProject();
        else if (action === "new-file") newFile();
        else if (action === "upload-file") {
          const input = document.getElementById("file-upload-input");
          if (input) { input.value = ""; input.click(); }
        }
        return;
      }
      const treeAct = e.target.closest("[data-tree-action]");
      if (treeAct) {
        e.stopPropagation();
        const row = treeAct.closest(".tree-row");
        if (!row) return;
        if (treeAct.dataset.treeAction === "rename") renameItem(row.dataset.path, row.dataset.treeType);
        else if (treeAct.dataset.treeAction === "delete") deleteItem(row.dataset.path, row.dataset.treeType);
        return;
      }
      const row = e.target.closest(".tree-row");
      if (!row) return;
      const path = row.dataset.path;
      if (row.dataset.treeType === "folder") {
        P.selectedFolder = path;
        if (P.collapsed.has(path)) P.collapsed.delete(path);
        else P.collapsed.add(path);
        renderFilesPanel();
      } else {
        openFile(path);
      }
    });

    const upload = document.getElementById("file-upload-input");
    if (upload) upload.addEventListener("change", () => {
      const files = Array.from(upload.files || []);
      upload.value = "";
      if (files.length) uploadFiles(files);
    });

    // Ctrl+S внутри представления (если фокус не в textarea).
    // Слушатель вешаем на свежий #projects-layout, чтобы не накапливать обработчики на #view.
    const layout = document.getElementById("projects-layout");
    if (layout) layout.addEventListener("keydown", (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
        if (e.target && e.target.id === "code-editor") return; // обработано в редакторе
        if (E.path && E.editable && !E.image && !E.binary) {
          e.preventDefault();
          saveCurrentFile();
        }
      }
    });
  }

  async function renderProjects(params, seq) {
    const view = document.getElementById("view");
    if (!view) return;
    view.className = "view view-projects";
    P.loadSeq++;
    resetEditorState();
    P.selectedPath = null;
    view.innerHTML = shellHtml();
    bindShell(seq);
    renderProjectsList();
    // Показываем скелет до загрузки
    const tree = document.getElementById("file-tree");
    if (tree) tree.innerHTML = '<div class="tree-empty"><span class="spinner"></span><div>Загружаем проекты…</div></div>';
    try {
      await reloadProjects(P.activeId, seq);
      if (!isCurrent(seq)) return;
      renderProjectsList();
      renderFilesPanel();
      renderEditor();
    } catch (err) {
      if (!isCurrent(seq)) return;
      A.toast(A.errorMessage(err), "error");
      renderProjectsList();
      renderFilesPanel();
      renderEditor();
    }
  }

  function onLeave() {
    P.loadSeq++;
    if (E.dirty) { E.dirty = false; }
    resetEditorState();
    P.selectedPath = null;
  }

  // Ctrl+S в любом месте страницы проектов, даже если фокус ушёл с редактора
  // (например, после закрытия модального окна).
  document.addEventListener("keydown", (e) => {
    if (!(e.ctrlKey || e.metaKey) || String(e.key || "").toLowerCase() !== "s") return;
    if (e.defaultPrevented) return;
    if (!S.route || S.route.name !== "projects") return;
    if (!currentProject()) return;
    if (document.querySelector("#modal-root .modal-overlay")) return;
    const t = e.target;
    if (t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable)) return;
    if (E.path && E.editable && !E.image && !E.binary && !E.loading) {
      e.preventDefault();
      saveCurrentFile();
    }
  });

  A.projects = {
    render: renderProjects,
    onLeave,
    hasUnsaved: () => !!E.dirty,
    discardChanges,
    openImageModal,
  };
})(window);
