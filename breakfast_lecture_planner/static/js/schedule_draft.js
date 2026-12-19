(() => {
  const panel = document.getElementById("schedule-draft-error");
  if (!panel) return;
  const form = panel.closest("form");
  const rollback = panel.querySelector("[data-draft-rollback]");
  const undo = form.querySelector("[data-draft-undo-rollback]");
  const message = panel.querySelector("[data-draft-message]");
  const warningPanel = document.getElementById("schedule-draft-warning");
  const warningList = warningPanel.querySelector("ol");
  const controls = panel.closest(".schedule-editor-controls");
  const container = form.closest(".main-post-editor");
  const spacer = form.querySelector("[data-draft-controls-spacer]");
  let audioContext;
  let sound;
  async function enableSound() {
    try {
      const Audio = window.AudioContext || window.webkitAudioContext;
      if (!Audio) return;
      if (!audioContext) {
        audioContext = new Audio();
        sound = fetch(panel.dataset.errorSound)
          .then((response) => response.arrayBuffer())
          .then((bytes) => audioContext.decodeAudioData(bytes))
          .catch(() => null);
      }
      await audioContext.resume();
    } catch { /* A browser may disable audio. */ }
  }
  async function playError() {
    const buffer = await sound;
    if (!buffer || panel.hidden || audioContext?.state !== "running") return;
    const source = audioContext.createBufferSource();
    const gain = audioContext.createGain();
    gain.gain.value = 0.45;
    source.buffer = buffer;
    source.connect(gain).connect(audioContext.destination);
    source.start();
  }
  document.addEventListener("click", (event) => {
    if (event.target.closest("#edit-post-btn-up, #edit-post-btn-down, #main-post-editor-form")) enableSound();
  }, true);
  form.addEventListener("keydown", enableSound, true);

  function positionWarning() {
    const top = window.visualViewport?.offsetTop || 0;
    const bounds = form.getBoundingClientRect();
    const toolbar = form.querySelector(".ck-editor__top");
    const pin = !!session && bounds.top <= top && bounds.bottom > top;
    controls.classList.toggle("is-error-pinned", pin);
    container.classList.toggle("has-pinned-toolbars", pin);
    spacer.hidden = !pin;
    container.style.setProperty("--schedule-viewport-top", `${top}px`);
    const height = window.visualViewport?.height || window.innerHeight;
    const openBody = controls.querySelector("details[open]:not([hidden]) .schedule-draft-notice-body");
    const controlsHeight = controls.offsetHeight - (openBody?.offsetHeight || 0);
    container.style.setProperty("--schedule-notice-body-height", `${Math.max(32, height - controlsHeight - 64)}px`);
    if (!pin) {
      controls.style.removeProperty("left");
      controls.style.removeProperty("width");
      return;
    }
    controls.style.left = `${bounds.left}px`;
    controls.style.width = `${bounds.width}px`;
    container.style.setProperty("--schedule-toolbar-left", `${bounds.left}px`);
    container.style.setProperty("--schedule-toolbar-width", `${bounds.width}px`);
    container.style.setProperty("--schedule-editor-controls-height", `${controls.offsetHeight}px`);
    spacer.style.height = `${controls.offsetHeight + (toolbar?.offsetHeight || 0)}px`;
  }
  window.addEventListener("resize", positionWarning);
  window.addEventListener("scroll", positionWarning, { passive: true });
  window.visualViewport?.addEventListener("resize", positionWarning);
  window.visualViewport?.addEventListener("scroll", positionWarning);
  if (window.ResizeObserver) new ResizeObserver(positionWarning).observe(controls);
  const preview = document.getElementById("schedule-day-preview");
  const picker = preview.querySelector("select");
  let previewDays = [];
  picker.addEventListener("change", () => {
    preview.querySelector("[data-preview-text]").textContent =
      previewDays.find((day) => day.date === picker.value)?.text || "На этот день текста нет.";
  });
  document.getElementById("preview-schedule-days").addEventListener("click", async (event) => {
    const button = event.currentTarget;
    const s = session;
    if (!s) return;
    const draft = s.editor.getData();
    const body = new FormData(form);
    body.set("content", draft);
    body.set("action", "validate-schedule-draft");
    body.set("edit_lock_token", window.scheduleEditLock.token);
    body.set("preview", "1");
    button.disabled = true;
    try {
      const response = await fetch(form.action, { method: "POST", body });
      const result = await response.json();
      if (session !== s || draft !== s.editor.getData()) return;
      if (!response.ok) throw new Error(result.error || "Не удалось показать расписание по дням.");
      previewDays = result.preview;
      picker.replaceChildren(...previewDays.map((day) => new Option(day.date, day.date)));
      picker.dispatchEvent(new Event("change"));
      preview.hidden = false;
    } catch (error) {
      if (session === s && draft === s.editor.getData()) report(error.message, true);
    } finally {
      button.disabled = false;
    }
  });
  let session;

  function report(error, expand = false) {
    if (!session) return;
    const isNew = !!error && (panel.hidden || message.textContent !== error);
    if (error && (expand || isNew)) panel.open = true;
    if (!error) panel.open = false;
    if (panel.open) warningPanel.open = false;
    message.textContent = error;
    const count = error ? error.split("\n").filter(Boolean).length : 0;
    panel.querySelector("summary").textContent = count > 1 ? `Ошибка (${count})` : "Ошибка";
    panel.hidden = !error;
    rollback.hidden = session.valid == null;
    positionWarning();
    if (isNew) playError();
  }

  function showWarnings(warnings = []) {
    const isNew = warnings.length && JSON.stringify(warnings) !== warningPanel.dataset.messages;
    warningPanel.dataset.messages = JSON.stringify(warnings);
    warningPanel.hidden = !warnings.length;
    if (!warnings.length) warningPanel.open = false;
    else if (!panel.open && isNew) warningPanel.open = true;
    warningPanel.querySelector("summary").textContent = warnings.length > 1
      ? `Предупреждение (${warnings.length})` : "Предупреждение";
    warningList.replaceChildren(...warnings.map((warning) => {
      const item = document.createElement("li");
      item.textContent = warning;
      return item;
    }));
    positionWarning();
  }

  panel.addEventListener("toggle", () => {
    if (panel.open && !panel.hidden) warningPanel.open = false;
    else if (!warningPanel.hidden && session) warningPanel.open = true;
    positionWarning();
  });
  warningPanel.querySelector("summary").addEventListener("click", (event) => {
    if (panel.open && !panel.hidden) event.preventDefault();
  });
  warningPanel.addEventListener("toggle", positionWarning);

  function store(s, draft) {
    try {
      if (draft === s.base) localStorage.removeItem(s.key);
      else localStorage.setItem(s.key, JSON.stringify({ base: s.base, draft, valid: s.valid }));
    } catch (error) {
      console.warn("Не удалось сохранить черновик в браузере.", error);
    }
  }

  function schedule(s, delay = 2000) {
    clearTimeout(s.timer);
    s.timer = setTimeout(() => validate(s), delay);
  }

  async function validate(s) {
    if (session !== s || s.pending) return;
    const draft = s.editor.getData();
    if (draft === s.checked) return;
    const body = new FormData(form);
    body.set("content", draft);
    body.set("action", "validate-schedule-draft");
    body.set("edit_lock_token", window.scheduleEditLock.token);
    s.pending = true;
    try {
      const response = await fetch(form.action, { method: "POST", body });
      const result = await response.json();
      if (session !== s) return;
      if (response.ok) {
        s.valid = draft;
        store(s, s.editor.getData());
      }
      if (draft !== s.editor.getData()) return;
      s.checked = draft;
      showWarnings(result.warnings);
      report(response.ok ? "" : result.error || "Не удалось проверить расписание.");
    } catch {
      if (session === s && draft === s.editor.getData()) {
        report("Не удалось проверить расписание. Черновик не опубликован.");
      }
    } finally {
      s.pending = false;
      if (session === s && s.editor.getData() !== draft) schedule(s);
    }
  }

  rollback.addEventListener("click", () => {
    if (session?.valid != null) {
      session.beforeRollback = session.editor.getData();
      session.editor.setData(session.valid);
      undo.hidden = false;
      report("");
      session.editor.editing.view.focus();
    }
  });
  undo.addEventListener("click", () => {
    if (!session || session.beforeRollback == null) return;
    session.editor.setData(session.beforeRollback);
    undo.hidden = true;
    session.editor.editing.view.focus();
  });

  window.mainScheduleDraft = {
    start(editor, user) {
      const s = { editor, key: `main-schedule-draft:${user}`, base: editor.getData(), valid: null };
      session = s;
      showWarnings();
      undo.hidden = true;
      preview.hidden = true;
      report("");
      try {
        const saved = JSON.parse(localStorage.getItem(s.key));
        if (saved?.base === s.base && typeof saved.draft === "string") {
          s.valid = saved.valid ?? null;
          editor.setData(saved.draft);
        } else if (saved && typeof saved.draft === "string") {
          const link = document.createElement("a");
          link.href = URL.createObjectURL(new Blob([saved.draft], { type: "text/html;charset=utf-8" }));
          link.download = "schedule-draft.html";
          link.click();
          setTimeout(() => URL.revokeObjectURL(link.href), 1000);
          report("Опубликованное расписание изменилось. Старый черновик скачан для сверки.");
        }
      } catch (error) {
        console.warn(error);
      }
      s.changed = () => {
        preview.hidden = true;
        undo.hidden = true;
        const draft = editor.getData();
        const largeChange = Math.abs(draft.length - (s.lastLength ?? s.base.length)) >= 400;
        s.lastLength = draft.length;
        store(s, draft);
        schedule(s, largeChange ? 250 : 2000);
      };
      editor.model.document.on("change:data", s.changed);
      schedule(s, 0);
    },
    hasChanges() {
      return !!session && session.editor.getData() !== session.base;
    },
    discard({ restorePublished = false } = {}) {
      if (!session) return;
      const s = session;
      session = null;
      clearTimeout(s.timer);
      s.editor.model.document.off("change:data", s.changed);
      if (restorePublished && s.editor.getData() !== s.base) s.editor.setData(s.base);
      try { localStorage.removeItem(s.key); } catch { /* Storage is optional. */ }
      panel.hidden = true;
      showWarnings();
      positionWarning();
    },
    report,
  };
})();
