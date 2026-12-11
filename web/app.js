(() => {

  const emptySession = () => ({
    transcript_text: "", source_filename: "", selected_language_label: "English", segments: [],
    key_terms: "", project_name: "", current_project_file: "", notes_text: "",
  });

  const state = {
    projects: [], liveSocket: null, liveState: "idle", liveSegments: [], liveText: "",
    liveTrack: "original", liveTranslationSegments: [], liveTranslationTarget: "", packDownloading: false,
    fileMode: "offline", confirmingUpload: false,
    stage: "intake", media: null, uploading: false, bootstrap: null, activeJobId: null,
    session: emptySession(), lastRunInfo: "",
    autosaveTimer: null, pendingSave: Promise.resolve(),
  };

  const $ = (id) => document.getElementById(id);
  if (location.protocol === "file:") return;
  $("startup-title").textContent = "Opening Transcript Studio";
  $("startup-detail").textContent = "";

  async function api(url, options = {}) {
    const resp = await fetch(url, options);
    if (!resp.ok) {
      let msg = `Request failed (${resp.status})`;
      try {
        const data = await resp.json();
        if (data.detail) msg = data.detail;
      } catch (_) {}
      throw new Error(msg);
    }
    return resp.json();
  }

  function showToast(message, { isError = false, durationMs = 3400 } = {}) {
    const region = $("toast-region");
    const live = $("toast-live");
    live.textContent = message;

    const el = document.createElement("div");
    el.className = `toast${isError ? " is-error" : ""}`;
    const span = document.createElement("span");
    span.textContent = message;
    const close = document.createElement("button");
    close.type = "button";
    close.className = "toast-close";
    close.setAttribute("aria-label", "Dismiss notification");
    close.textContent = "×";
    close.addEventListener("click", () => el.remove());
    el.append(span, close);
    region.appendChild(el);
    const notices = region.querySelectorAll(".toast");
    if (notices.length > 2) notices[0].remove();

    if (durationMs > 0) {
      setTimeout(() => {
        if (!el.matches(":focus-within")) el.remove();
      }, durationMs);
    }
  }

  const jsonPost = (body) => ({
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });

  let collapseSidebar;
  let refreshCloudKey;

  function wireSidebar() {
    const setCollapsed = (closed, moveFocus = true) => {
      $("app-shell").classList.toggle("sidebar-collapsed", closed);
      $("expand-sidebar-btn").hidden = !closed;
      $("expand-sidebar-btn").setAttribute("aria-expanded", !closed);
      $("collapse-sidebar-btn").setAttribute("aria-expanded", !closed);
      if (moveFocus) $(closed ? "expand-sidebar-btn" : "collapse-sidebar-btn").focus();
    };
    document.querySelectorAll(".nav-item").forEach((button) => {
      button.addEventListener("click", () => switchPage(button.dataset.page));
    });
    collapseSidebar = () => setCollapsed(true, false);
    $("collapse-sidebar-btn").addEventListener("click", () => setCollapsed(true));
    $("expand-sidebar-btn").addEventListener("click", () => setCollapsed(false));
    if (matchMedia("(max-width: 680px)").matches) setCollapsed(true, false);
    $("sidebar").addEventListener("keydown", (event) => {
      if (event.key === "Escape") setCollapsed(true);
    });
  }

  function showStage(stage) {
    state.stage = stage;
    const processing = stage === "processing";
    $("dropzone").hidden = processing || Boolean(state.media);
    $("source-card").hidden = processing || !state.media;
    $("transcribe-form").hidden = processing;
    $("processing-card").hidden = !processing;
    $("transcribe-btn").hidden = !state.media || processing;
    $("transcribe-btn").disabled = !state.bootstrap;
    const workspace = stage === "workspace";
    $("stage-intake").hidden = workspace;
    $("stage-workspace").hidden = !workspace;
    if (workspace) syncWorkspaceAudioDock();
    updateResumeLink();
  }

  async function handleFileUpload(file) {
    if (!file || state.uploading) return;
    state.uploading = true;
    const previous = state.media;
    const formData = new FormData();
    formData.append("file", file);
    try {
      $("dropzone").hidden = true;
      $("source-card").hidden = false;
      $("source-card").setAttribute("aria-busy", "true");
      $("change-file-btn").disabled = true;
      $("file-name").textContent = "Loading " + file.name + "…";
      $("intake-audio-player").hidden = true;
      state.media = await api("/api/media/upload", { method: "POST", body: formData });
      showToast("Loaded " + state.media.name);
    } catch (error) {
      state.media = previous;
      showToast(error.message, { isError: true });
    } finally {
      state.uploading = false;
      $("source-card").removeAttribute("aria-busy");
      $("change-file-btn").disabled = false;
      renderFile();
      showStage("intake");
    }
  }

  function renderFile() {
    const media = state.media;
    const player = $("intake-audio-player");
    player.hidden = !media;
    if (!media) {
      player.removeAttribute("src");
      return;
    }
    $("file-name").textContent = media.name;
    $("file-ext").textContent = media.extension;
    $("file-size").textContent = media.size_human;
    $("file-duration").textContent = media.duration_human;
    const quality = media.audio_quality || {};
    const badge = $("file-audio-quality");
    badge.textContent = "Audio: " + (quality.quality || "Ready");
    badge.classList.toggle("needs-boost", Boolean(quality.needs_normalization));
    $("file-quality-hint").textContent = quality.suggestion || "";
    if (player.getAttribute("src") !== media.audio_url) player.src = media.audio_url;
  }

  function wireUpload() {
    const input = $("media-file-input");
    const zone = $("dropzone");
    const pick = () => {
      input.value = "";
      input.click();
    };
    $("browse-file-btn").addEventListener("click", (event) => {
      event.stopPropagation();
      pick();
    });
    zone.addEventListener("click", (event) => {
      if (event.target !== input) pick();
    });
    $("change-file-btn").addEventListener("click", pick);
    input.addEventListener("change", () => handleFileUpload(input.files?.[0]));
    zone.addEventListener("dragover", (event) => {
      event.preventDefault();
      zone.classList.add("is-dragover");
    });
    zone.addEventListener("dragleave", () => zone.classList.remove("is-dragover"));
    zone.addEventListener("drop", (event) => {
      event.preventDefault();
      zone.classList.remove("is-dragover");
      handleFileUpload(event.dataTransfer?.files?.[0]);
    });
  }

  function fillSelect(selectEl, options, selectedValue) {
    selectEl.innerHTML = "";
    for (const opt of options) {
      const el = document.createElement("option");
      el.value = opt.value;
      el.textContent = opt.label;
      if (opt.disabled) el.disabled = true;
      if (opt.value === selectedValue) el.selected = true;
      selectEl.appendChild(el);
    }
  }

  function updatePresetHint() {
    const presets = state.bootstrap?.presets || [];
    const quality = $("tx-quality").value;
    const engine = $("tx-engine").value;
    const preset = presets.find((p) => p.label === quality);
    const hint = $("preset-hint");
    if (!preset) {
      hint.textContent = "";
      return;
    }
    const isCached = Boolean(preset.cached?.[engine]);
    const cacheText = isCached
      ? `<span class="is-cached">Ready offline</span>`
      : `Downloads ${preset.size} on first run`;
    const ramText = preset.ram_warning
      ? ` · <span class="is-warn">Heavy on 8 GB RAM</span>`
      : "";
    hint.innerHTML = state.fileMode === "online" ? "No local model download" : `${preset.model} model · ${cacheText}${ramText}`;
    $("tx-normalize").checked = Boolean(preset.normalize);
  }

  function applyBootstrap(data) {
    state.bootstrap = data;
    const settings = data.settings || {};
    const options = (values) => values.map((value) => ({ value, label: value }));
    const engines = data.engines.map((engine) => ({
      value: engine.id,
      label: engine.label + (engine.available ? "" : " (Unavailable)"),
      disabled: !engine.available,
    }));
    fillSelect($("tx-language"), options(data.languages), data.session?.selected_language_label || settings.language_label);
    fillSelect($("tx-quality"), options(data.presets.map((preset) => preset.label)), settings.quality_label);
    fillSelect($("tx-cloud-model"), (data.cloud_models || []).map((value) => ({
      value, label: value.endsWith("-turbo") ? "Large v3 Turbo" : "Large v3",
    })));
    fillSelect($("tx-engine"), engines, engines.find((engine) => engine.value === settings.engine && !engine.disabled)?.value || "faster-whisper");
    fillSelect($("tx-vocab-profile"), [{ value: "", label: "None selected…" }, ...options(Object.keys(data.vocab_profiles || {}))], "");
    $("tx-key-terms").value = data.session?.key_terms || "";
    updatePresetHint();
  }

  function wireSettings() {
    const selectMode = (mode) => {
      state.fileMode = mode;
      const online = mode === "online";
      for (const id of ["offline-quality", "offline-engine"]) $(id).hidden = online;
      for (const id of ["online-quality", "online-detail"]) $(id).hidden = !online;
      for (const item of ["offline", "online"]) {
        $("mode-" + item).classList.toggle("is-active", item === mode);
        $("mode-" + item).setAttribute("aria-pressed", item === mode);
      }
      updatePresetHint();
    };
    $("mode-offline").addEventListener("click", () => selectMode("offline"));
    $("mode-online").addEventListener("click", () => selectMode("online"));
    $("cloud-settings-btn").addEventListener("click", () => {
      switchPage("settings");
      $("cloud-key").focus();
    });
    $("tx-quality").addEventListener("change", updatePresetHint);
    $("tx-engine").addEventListener("change", updatePresetHint);
    $("tx-vocab-profile").addEventListener("change", (event) => {
      const terms = state.bootstrap?.vocab_profiles?.[event.target.value];
      if (terms) {
        $("tx-key-terms").value = terms;
        $("tx-key-terms").dispatchEvent(new Event("input"));
      }
    });
  }

  async function startTranscription(overrides = {}) {
    if (!state.media || state.uploading || state.confirmingUpload || state.stage === "processing" || !state.bootstrap) return;
    const returnStage = state.stage;
    const options = {
      media_id: state.media.media_id,
      language_label: $("tx-language").value,
      quality_label: $("tx-quality").value,
      engine: $("tx-engine").value,
      key_terms: $("tx-key-terms").value,
      normalize: $("tx-normalize").checked,
      mode: state.fileMode,
      cloud_model: $("tx-cloud-model").value,
      ...overrides,
    };
    if (options.mode === "online") {
      state.confirmingUpload = true;
      try {
        const { configured } = await api("/api/cloud/key");
        if (!configured) {
          showToast("Add a Groq API key in Settings to use Online.", { isError: true });
          $("cloud-settings-btn").focus();
          return;
        }
        options.upload_consent = await confirmModal(
          "Send audio to Groq?",
          "Groq will receive this recording’s extracted audio and any key terms. Check that you can share it and that your key is on the Free plan. Studio cannot verify your plan.",
          "Send to Groq"
        );
        if (!options.upload_consent || state.media?.media_id !== options.media_id) return;
      } catch (error) {
        showToast(error.message, { isError: true });
        return;
      } finally {
        state.confirmingUpload = false;
      }
    }
    $("processing-file-label").textContent = "Transcribing " + state.media.name;
    $("cancel-tx-btn").disabled = true;
    setProgress({ progress: 0, stage: "Preparing audio" });
    showStage("processing");
    try {
      const job = await api("/api/transcribe/start", jsonPost(options));
      state.activeJobId = job.job_id;
      $("cancel-tx-btn").disabled = false;
      watchTranscription(job.job_id, returnStage);
    } catch (error) {
      showStage(returnStage);
      showToast(error.message, { isError: true });
    }
  }

  function setProgress(data) {
    const pct = Math.max(0, Math.min(100, Math.round((data.progress || 0) * 100)));
    $("tx-progress-fill").style.width = pct + "%";
    $("tx-progress-track").setAttribute("aria-valuenow", pct);
    $("processing-pct").textContent = pct + "%";
    $("tx-progress-stage").textContent = data.stage || "Working";
  }

  function watchTranscription(jobId, returnStage) {
    const protocol = location.protocol === "https:" ? "wss:" : "ws:";
    const socket = new WebSocket(protocol + "//" + location.host + "/api/transcribe/ws/" + jobId);
    let failures = 0;
    function receive(data) {
      if (state.activeJobId !== jobId) return;
      setProgress(data);
      if (!["completed", "cancelled", "failed"].includes(data.status)) return;
      state.activeJobId = null;
      socket.close();
      if (data.status === "completed" && data.result) {
        completeTranscription(data.result);
      } else {
        showStage(returnStage);
        const cancelled = data.status === "cancelled";
        showToast(cancelled ? "Transcription cancelled" : data.error || "Transcription failed", { isError: !cancelled });
      }
    }
    socket.onmessage = (event) => receive(JSON.parse(event.data));
    socket.onclose = async function poll() {
      if (state.activeJobId !== jobId) return;
      try {
        receive(await api("/api/transcribe/status/" + jobId));
        failures = 0;
      } catch (error) {
        if (++failures >= 3) {
          state.activeJobId = null;
          showStage(returnStage);
          showToast(error.message, { isError: true });
        }
      }
      if (state.activeJobId === jobId) setTimeout(poll, 750);
    };
  }

  function wireProcessing() {
    $("transcribe-form").addEventListener("submit", (event) => {
      event.preventDefault();
      startTranscription();
    });
    $("cancel-tx-btn").addEventListener("click", async () => {
      const id = state.activeJobId;
      if (!id) return;
      $("cancel-tx-btn").disabled = true;
      try {
        await api("/api/transcribe/cancel/" + id, { method: "POST" });
      } catch (error) {
        $("cancel-tx-btn").disabled = false;
        showToast(error.message, { isError: true });
      }
    });
  }

  function completeTranscription(result) {
    state.session = {
      ...emptySession(), source_filename: result.source_filename,
      selected_language_label: result.selected_language_label, key_terms: $("tx-key-terms").value,
    };
    state.lastRunInfo = (result.detected_language || $("tx-language").value) + " · " + result.elapsed_sec + "s";
    showNewTranscript(result.text, result.segments, result.warnings);
    $("transcript-editor").focus();
    showToast("Transcription complete");
  }

  function syncWorkspaceAudioDock() {
    const dock = $("workspace-audio-dock");
    const player = $("workspace-audio-player");
    if (state.media?.audio_url) {
      dock.hidden = false;
      $("dock-audio-name").textContent = state.media.name;
      if (player.getAttribute("src") !== state.media.audio_url) {
        player.setAttribute("src", state.media.audio_url);
      }
      $("tool-retry-group").hidden = false;
    } else {
      dock.hidden = true;
      player.removeAttribute("src");
      $("tool-retry-group").hidden = true;
    }
  }

  function updateStageMeta() {
    const text = state.session.transcript_text || "";
    const words = text.trim() ? text.trim().split(/\s+/).length : 0;
    const mins = words ? Math.max(1, Math.round(words / 145)) : 0;

    $("stage-project-title").textContent =
      state.session.project_name || state.session.source_filename || "Untitled Draft";

    const parts = [];
    if (words) parts.push(`${words.toLocaleString()} words · ~${mins} min read`);
    if (state.session.segments?.length) parts.push(`${state.session.segments.length} segments`);
    if (state.lastRunInfo) parts.push(state.lastRunInfo);
    $("stage-meta").textContent = parts.join(" · ") || "Ready";

    const hasText = Boolean(text.trim());
    $("copy-btn").disabled = !hasText;
    $("open-export-btn").disabled = !hasText;
  }

  function setTranscriptState(text, segments = state.session.segments, { save = true } = {}) {
    state.session.transcript_text = text;
    state.session.segments = segments || [];
    $("transcript-editor").value = text;
    $("notes-editor").value = state.session.notes_text;
    renderTimestamps();
    updateStageMeta();
    if (save) editorChanged();
  }

  function showNewTranscript(text, segments, warnings = []) {
    $("warning-banner").textContent = warnings.join(" ");
    $("warning-banner").hidden = !warnings.length;
    $("find-bar").hidden = true;
    $("find-input").value = "";
    $("replace-input").value = "";
    $("find-count").textContent = "0 matches";
    $("export-status").hidden = true;
    showExport(false);
    setTranscriptState(text, segments);
    selectView("editor");
    showStage("workspace");
  }

  function wireEditor() {
    $("new-transcription-btn").addEventListener("click", () => {
      state.media = null;
      renderFile();
      showStage("intake");
      $("browse-file-btn").focus();
    });
    $("transcript-editor").addEventListener("input", (event) => {
      state.session.transcript_text = event.target.value;
      updateStageMeta();
      editorChanged();
    });
    $("copy-btn").addEventListener("click", async () => {
      try {
        try {
          await api("/api/clipboard", jsonPost({ text: state.session.transcript_text }));
        } catch {
          await navigator.clipboard.writeText(state.session.transcript_text);
        }
        showToast("Copied transcript");
      } catch (error) {
        showToast(error.message, { isError: true });
      }
    });
  }

  function confirmModal(title, message, confirmLabel = "Delete") {
    const dialog = $("confirm-dialog");
    $("confirm-title").textContent = title;
    $("confirm-message").textContent = message;
    $("confirm-ok-btn").textContent = confirmLabel;
    dialog.returnValue = "";
    dialog.showModal();
    return new Promise((resolve) => {
      dialog.addEventListener(
        "close",
        () => {
          const ok = dialog.returnValue === "confirm";
          dialog.returnValue = "";
          resolve(ok);
        },
        { once: true }
      );
    });
  }

  function promptModal(title, label, initialValue = "", okLabel = "Save") {
    const dialog = $("prompt-dialog");
    const input = $("prompt-input");
    $("prompt-title").textContent = title;
    $("prompt-label").textContent = label;
    $("prompt-ok-btn").textContent = okLabel;
    input.value = initialValue;
    dialog.returnValue = "";
    dialog.showModal();
    input.select();
    return new Promise((resolve) => {
      dialog.addEventListener(
        "close",
        () => {
          const val = dialog.returnValue === "confirm" ? input.value.trim() : null;
          dialog.returnValue = "";
          resolve(val);
        },
        { once: true }
      );
    });
  }

  function updateResumeLink() {
    const btn = $("resume-session-btn");
    const hasDraft = Boolean((state.session.transcript_text || "").trim());
    if (!hasDraft || state.stage !== "intake" || state.media) {
      btn.hidden = true;
      return;
    }
    const label = state.session.project_name || state.session.source_filename || "Previous draft";
    const words = state.session.transcript_text.trim().split(/\s+/).length;
    btn.textContent = `Resume last transcript: ${label} (${words.toLocaleString()} words) →`;
    btn.hidden = false;
  }

  async function saveCurrentAsProject() {
    if (!state.session.transcript_text.trim()) {
      showToast("Transcript is empty.", { isError: true });
      return;
    }
    const suggested =
      state.session.project_name ||
      (state.session.source_filename || "").replace(/\.[^.]+$/, "") ||
      "Untitled Transcript";
    const name = await promptModal("Save Project", "Project name", suggested, "Save");
    if (!name) return;
    try {
      const saved = await api("/api/projects", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name,
          transcript_text: state.session.transcript_text,
          source_filename: state.session.source_filename,
          selected_language_label: state.session.selected_language_label,
          segments: state.session.segments,
          key_terms: $("tx-key-terms").value,
          notes_text: state.session.notes_text,
        }),
      });
      state.session.project_name = saved.name;
      state.session.current_project_file = saved.file;
      updateStageMeta();
      editorChanged();
      loadProjects();
      showToast(`Saved project "${saved.name}"`);
    } catch (err) {
      showToast(err.message, { isError: true });
    }
  }

  function editorChanged() {
    clearTimeout(state.autosaveTimer);
    state.autosaveTimer = setTimeout(() => {
      const request = jsonPost(state.session);
      state.pendingSave = state.pendingSave.then(() => api("/api/session", request)).catch((error) => {
        showToast("Draft was not saved: " + error.message, { isError: true });
      });
    }, 450);
  }

  function wireDraft() {
    $("resume-session-btn").addEventListener("click", () => showStage("workspace"));
    $("tool-save-btn").addEventListener("click", () => {
      $("tools-popover").hidePopover();
      saveCurrentAsProject();
    });
    $("clear-workspace-btn").addEventListener("click", async () => {
      $("tools-popover").hidePopover();
      if (!await confirmModal("Discard Current Draft?", "Saved projects will not be deleted.", "Discard")) return;
      clearTimeout(state.autosaveTimer);
      await state.pendingSave;
      try {
        await api("/api/session/clear", { method: "POST" });
        state.media = null;
        state.lastRunInfo = "";
        state.session = emptySession();
        $("warning-banner").hidden = true;
        renderFile();
        setTranscriptState("", [], { save: false });
        showStage("intake");
        showToast("Draft discarded");
      } catch (error) {
        showToast(error.message, { isError: true });
      }
    });
    document.addEventListener("keydown", (event) => {
      if (state.stage === "workspace" && (event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "s") {
        event.preventDefault();
        saveCurrentAsProject();
      }
    });
  }

  function wireTools() {
    const hideTools = () => $("tools-popover").hidePopover();
    const openFind = () => {
      $("find-bar").hidden = false;
      $("find-input").focus();
    };
    $("tool-find-btn").addEventListener("click", () => {
      hideTools();
      openFind();
    });
    document.addEventListener("keydown", (event) => {
      if (state.stage === "workspace" && (event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "f") {
        event.preventDefault();
        openFind();
      }
    });
    for (const [id, action, label] of [
      ["tool-clean-btn", "clean", "Removed filler hesitations"],
      ["tool-format-btn", "format", "Formatted paragraphs"],
    ]) {
      $(id).addEventListener("click", async () => {
        hideTools();
        const text = state.session.transcript_text;
        if (!text.trim()) return;
        try {
          const result = await api("/api/text/" + action, jsonPost({ text }));
          if (state.session.transcript_text !== text) return;
          setTranscriptState(result.text);
          showToast(label);
        } catch (error) {
          showToast(error.message, { isError: true });
        }
      });
    }
    $("retry-english-btn").addEventListener("click", () => {
      hideTools();
      startTranscription({ language_label: "English" });
    });
    $("retry-high-btn").addEventListener("click", () => {
      hideTools();
      startTranscription({ mode: "offline", quality_label: "High Accuracy" });
    });

    const input = $("find-input");
    const editor = $("transcript-editor");
    function matcher() {
      const term = input.value;
      if (!term) return null;
      return new RegExp(term.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "giu");
    }
    function refreshFind() {
      renderTimestamps(input.value);
      const regex = matcher();
      const count = regex ? Array.from(editor.value.matchAll(regex)).length : 0;
      $("find-count").textContent = count + (count === 1 ? " match" : " matches");
    }
    input.addEventListener("input", refreshFind);
    editor.addEventListener("input", refreshFind);
    $("close-find-btn").addEventListener("click", () => {
      $("find-bar").hidden = true;
      $("tools-menu-btn").focus();
    });
    $("find-next-btn").addEventListener("click", () => {
      const regex = matcher();
      if (!regex) return;
      regex.lastIndex = editor.selectionEnd;
      const match = regex.exec(editor.value) || regex.exec(editor.value);
      if (match) {
        editor.focus();
        editor.setSelectionRange(match.index, match.index + match[0].length);
      }
    });
    $("replace-one-btn").addEventListener("click", () => {
      const regex = matcher();
      if (!regex) return;
      const { selectionStart: start, selectionEnd: end, value } = editor;
      if (value.slice(start, end).match(regex)?.[0] !== value.slice(start, end)) {
        $("find-next-btn").click();
        return;
      }
      const replacement = $("replace-input").value;
      setTranscriptState(value.slice(0, start) + replacement + value.slice(end));
      editor.setSelectionRange(start + replacement.length, start + replacement.length);
      refreshFind();
    });
    $("replace-all-btn").addEventListener("click", () => {
      const regex = matcher();
      if (!regex) return;
      setTranscriptState(editor.value.replace(regex, () => $("replace-input").value));
      refreshFind();
    });
    document.querySelectorAll(".seg-btn").forEach((button) => {
      button.addEventListener("click", () => $("find-bar").hidden = true);
    });
  }

  function formatTime(seconds) {
    const total = Math.max(0, Math.floor(seconds || 0));
    const h = Math.floor(total / 3600);
    const m = Math.floor((total % 3600) / 60);
    const s = total % 60;
    const pad = (n) => String(n).padStart(2, "0");
    return h > 0 ? `${pad(h)}:${pad(m)}:${pad(s)}` : `${pad(m)}:${pad(s)}`;
  }

  function renderTimestamps(filterQuery = "") {
    const container = $("timestamps-list");
    const segs = state.session.segments || [];
    if (!segs.length) {
      container.innerHTML = `<div class="empty-state">No timed segments available for this draft.</div>`;
      return;
    }
    const q = filterQuery.trim().toLowerCase();
    const filtered = q ? segs.filter((s) => String(s.text || "").toLowerCase().includes(q)) : segs;
    if (!filtered.length) {
      const empty = document.createElement("div");
      empty.className = "empty-state";
      empty.textContent = "No matching segments.";
      container.replaceChildren(empty);
      return;
    }

    container.innerHTML = "";
    for (const seg of filtered) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "seg-row";
      btn.innerHTML = `<span class="seg-time">${formatTime(seg.start)}</span><span class="seg-text"></span>`;
      btn.querySelector(".seg-text").textContent = seg.text;
      btn.addEventListener("click", () => {
        const audio = $("workspace-audio-player");
        if (audio && audio.getAttribute("src")) {
          audio.currentTime = Math.max(0, Number(seg.start || 0));
          audio.play().catch(() => {});
        } else {
          showToast(`Timestamp ${formatTime(seg.start)} — load the original file to play from here.`);
        }
      });
      container.appendChild(btn);
    }
  }

  function wireViews() {
    $("notes-editor").addEventListener("input", (event) => {
      state.session.notes_text = event.target.value;
      editorChanged();
    });
    document.querySelectorAll(".seg-btn").forEach((button) => {
      button.addEventListener("click", () => selectView(button.dataset.view));
    });
    $("generate-notes-btn").addEventListener("click", async () => {
      const text = state.session.transcript_text;
      if (!text.trim()) return;
      try {
        const response = await api("/api/text/notes", jsonPost({ text }));
        if (state.session.transcript_text !== text) return;
        state.session.notes_text = response.notes;
        $("notes-editor").value = response.notes;
        editorChanged();
      } catch (error) {
        showToast(error.message, { isError: true });
      }
    });
  }

  function selectView(view) {
    document.querySelectorAll(".seg-btn").forEach((button) => {
      const active = button.dataset.view === view;
      button.classList.toggle("is-active", active);
      button.setAttribute("aria-pressed", active);
    });
    document.querySelectorAll(".stage-pane").forEach((pane) => {
      pane.classList.toggle("is-active", pane.id === "pane-" + view);
    });
  }

  function showExport(open) {
    $("export-drawer").hidden = !open;
    $("open-export-btn").setAttribute("aria-expanded", open);
  }

  function wireExports() {
    $("open-export-btn").addEventListener("click", () => showExport($("export-drawer").hidden));
    $("close-export-btn").addEventListener("click", () => {
      showExport(false);
      $("open-export-btn").focus();
    });
    const formats = Array.from(document.querySelectorAll(".export-fmt-btn"));
    for (const button of formats) {
      button.addEventListener("click", async () => {
        const session = state.session;
        for (const format of formats) format.disabled = true;
        try {
          const result = await api("/api/export", jsonPost({
            export_type: button.dataset.fmt,
            template: $("export-template").value,
            filename: session.project_name || session.source_filename || "transcription",
            language: session.selected_language_label,
            text: session.transcript_text,
            segments: session.segments,
          }));
          if (session !== state.session) return;
          const status = $("export-status");
          const text = document.createElement("span");
          text.textContent = "Saved: " + result.files.map((file) => file.name).join(", ");
          const open = document.createElement("button");
          open.type = "button";
          open.className = "btn btn-ghost btn-xs";
          open.textContent = "Show in Finder";
          open.addEventListener("click", async () => {
            try {
              await api("/api/open-folder", jsonPost({ target: "exports" }));
            } catch (error) {
              showToast(error.message, { isError: true });
            }
          });
          status.replaceChildren(text, open);
          status.hidden = false;
        } catch (error) {
          showToast(error.message, { isError: true });
        } finally {
          for (const format of formats) format.disabled = false;
        }
      });
    }
  }

  function switchPage(page) {
    for (const button of document.querySelectorAll(".nav-item")) {
      const active = button.dataset.page === page;
      button.classList.toggle("is-active", active);
      if (active) button.setAttribute("aria-current", "page");
      else button.removeAttribute("aria-current");
    }
    for (const section of document.querySelectorAll(".page")) {
      section.classList.toggle("is-active", section.id === "page-" + page);
    }
    if (page === "library") loadProjects();
    if (page === "vocab") renderVocabulary();
    if (page === "settings") {
      loadStorage();
      refreshCloudKey();
    }
    if (page === "live") updateLiveTranslationControl();
    if (matchMedia("(max-width: 680px)").matches) {
      collapseSidebar();
      document.querySelector("#page-" + page + " h1")?.focus();
    }
  }

  function liveStatus(status) {
    state.liveState = status;
    const active = status !== "idle";
    $("live-status-text").textContent = {
      idle: "Idle", starting: "Opening microphone…", listening: "Listening", paused: "Paused",
      stopping: "Stopping…", draining: "Mic off · finishing captions…",
    }[status];
    $("live-status-dot").classList.toggle("is-listening", status === "listening");
    $("live-status-dot").classList.toggle("is-paused", status === "paused");
    $("live-start-btn").disabled = active || Boolean(state.liveSocket) || !state.bootstrap;
    $("live-stop-btn").disabled = !["starting", "listening", "paused"].includes(status);
    $("live-pause-btn").disabled = !["listening", "paused"].includes(status);
    $("live-clear-btn").disabled = ["starting", "stopping", "draining"].includes(status);
    $("live-pause-btn").textContent = status === "paused" ? "Resume" : "Pause";
    for (const id of ["live-device", "live-language", "live-model", "live-engine"]) $(id).disabled = active;
    updateLiveTranslationControl();
    if (!active) $("live-vu-fill").style.width = "0%";
  }

  function resetLiveCaptions() {
    $("live-export-actions").hidden = true;
    state.liveSegments = [];
    state.liveText = "";
    state.liveTranslationSegments = [];
    $("live-translation-text").replaceChildren();
    $("live-translation-empty").hidden = false;
    $("live-translate-warning").hidden = true;
    $("live-confirmed").replaceChildren();
    $("live-partial").hidden = true;
    $("live-empty").hidden = false;
    $("live-timer").textContent = "00:00";
  }

  function liveSourceLanguage() {
    return { English: "en", Portuguese: "pt" }[$("live-language").value];
  }

  function updateLiveTranslationControl() {
    const source = liveSourceLanguage();
    const info = state.bootstrap?.live_translation;
    const checkbox = $("live-translate");
    const installed = Boolean(info?.installed?.[source]);
    checkbox.disabled = Boolean(state.liveSocket) || !info?.runtime || !installed;
    if (!installed && !state.liveSocket) checkbox.checked = false;
    $("live-pack-btn").hidden = !info?.runtime || !source || installed;
    $("live-pack-btn").disabled = Boolean(state.liveSocket) || state.packDownloading;
    $("live-pack-btn").textContent = source === "pt" ? "Download Pack (69 MB)" : "Download Pack (66 MB)";
    $("live-translate-detail").textContent = !info ? "" : !source ? "Choose English or Portuguese."
      : !info.runtime ? "Optional Live translation setup required."
      : state.packDownloading ? "Downloading translation pack…"
      : (source === "pt" ? "Portuguese → English" : "English → Portuguese");
  }

  function activeLiveTrack() {
    const translated = state.liveTrack === "translated";
    return {
      text: translated ? state.liveTranslationSegments.map((segment) => segment.text).join("\n\n") : state.liveText,
      segments: [...(translated ? state.liveTranslationSegments : state.liveSegments)],
      language: translated ? state.liveTranslationTarget : state.liveLanguage,
    };
  }

  function selectLiveTrack(track) {
    state.liveTrack = track;
    for (const item of ["original", "translated"]) {
      $("live-" + item + "-track").hidden = item !== track;
      $("live-track-" + item).classList.toggle("is-active", item === track);
      $("live-track-" + item).setAttribute("aria-pressed", item === track);
    }
    updateLiveActions();
  }

  function updateLiveActions() {
    $("live-export-actions").hidden = state.liveTrack === "translated"
      ? !state.liveTranslationSegments.length : !state.liveText.trim();
  }

  function connectLive() {
    if (state.liveSocket || !state.bootstrap) return;
    const protocol = location.protocol === "https:" ? "wss:" : "ws:";
    const socket = new WebSocket(protocol + "//" + location.host + "/api/live");
    const translating = $("live-translate").checked;
    state.liveSocket = socket;
    liveStatus("starting");
    socket.onopen = () => socket.send(JSON.stringify({
      action: "start",
      device_index: $("live-device").value || "0",
      language_label: $("live-language").value,
      model_name: $("live-model").value,
      engine: $("live-engine").value,
      key_terms: $("tx-key-terms").value,
      translate: translating,
    }));
    socket.onmessage = (event) => {
      if (state.liveSocket !== socket) return;
      const message = JSON.parse(event.data);
      if (message.type === "status") {
        if (state.liveState === "stopping" && ["listening", "paused"].includes(message.state)) return;
        if (state.liveState === "starting" && message.state === "listening") {
          resetLiveCaptions();
          state.liveLanguage = $("live-language").value;
          state.liveTranslationTarget = state.liveLanguage === "Portuguese" ? "English" : "Portuguese";
          $("live-track-toolbar").hidden = !translating;
          selectLiveTrack("original");
        }
        liveStatus(message.state === "stopped" ? "idle" : message.state);
      } else if (message.type === "level") {
        $("live-vu-fill").style.width = Math.round((message.level || 0) * 100) + "%";
        $("live-timer").textContent = formatTime(message.elapsed);
        return;
      } else if (message.type === "partial") {
        $("live-partial").textContent = message.text;
        $("live-partial").hidden = !message.text;
        $("live-empty").hidden = Boolean(message.text || state.liveText);
      } else if (message.type === "committed") {
        state.liveSegments.push(message.segment);
        state.liveText = message.full_text;
        const paragraph = document.createElement("p");
        paragraph.textContent = message.segment.text;
        $("live-confirmed").append(paragraph);
        $("live-empty").hidden = true;
        $("live-partial").hidden = true;
        updateLiveActions();
      } else if (message.type === "translated") {
        state.liveTranslationSegments.push(message.segment);
        const caption = document.createElement("p");
        caption.textContent = message.segment.text;
        $("live-translation-text").append(caption);
        $("live-translation-empty").hidden = true;
        updateLiveActions();
      } else if (message.type === "translation_warning") {
        $("live-translate-warning").textContent = message.message;
        $("live-translate-warning").hidden = false;
      } else if (message.type === "capture_warning") {
        showToast(message.message, { isError: true });
      } else if (message.type === "cleared") {
        resetLiveCaptions();
      } else if (message.type === "error") {
        showToast(message.message, { isError: true });
        socket.close();
      }
      $("live-canvas").scrollTop = $("live-canvas").scrollHeight;
    };
    socket.onerror = () => showToast("Could not connect to Live", { isError: true });
    socket.onclose = () => {
      if (state.liveSocket !== socket) return;
      state.liveSocket = null;
      liveStatus("idle");
    };
  }

  function wireLive() {
    $("live-start-btn").addEventListener("click", connectLive);
    $("live-stop-btn").addEventListener("click", () => {
      const socket = state.liveSocket;
      if (socket?.readyState === WebSocket.CONNECTING) {
        socket.close();
        return;
      }
      if (socket?.readyState !== WebSocket.OPEN) return;
      liveStatus("stopping");
      socket.send(JSON.stringify({ action: "stop" }));
      setTimeout(() => {
        if (state.liveSocket !== socket || !["stopping", "draining"].includes(state.liveState)) return;
        state.liveSocket = null;
        socket.close();
        liveStatus("idle");
        showToast("Live did not confirm Stop. Completed captions are kept.", { isError: true });
      }, 7500);
    });
    $("goto-live-btn").addEventListener("click", () => switchPage("live"));
    $("live-pause-btn").addEventListener("click", () => liveCommand(state.liveState === "paused" ? "resume" : "pause"));
    $("live-language").addEventListener("change", updateLiveTranslationControl);
    $("live-track-original").addEventListener("click", () => selectLiveTrack("original"));
    $("live-track-translated").addEventListener("click", () => selectLiveTrack("translated"));
    $("live-pack-btn").addEventListener("click", async () => {
      const source = liveSourceLanguage();
      if (!source || state.packDownloading || state.liveSocket) return;
      state.packDownloading = true;
      updateLiveTranslationControl();
      try {
        state.bootstrap.live_translation = await api("/api/live/translation/download", jsonPost({ source }));
        if (source === liveSourceLanguage()) $("live-translate").checked = true;
        showToast("Translation pack ready");
      } catch (error) {
        showToast(error.message, { isError: true });
      } finally {
        state.packDownloading = false;
        updateLiveTranslationControl();
      }
    });
    $("live-clear-btn").addEventListener("click", () => {
      if (state.liveSocket?.readyState === WebSocket.OPEN) liveCommand("clear");
      else resetLiveCaptions();
    });
    $("live-to-editor-btn").addEventListener("click", async () => {
      if (!activeLiveTrack().text.trim()) return;
      if (state.session.transcript_text.trim() && !await confirmModal(
        "Replace current draft?", "Save the current draft as a project to keep it.", "Replace Draft"
      )) return;
      if (acceptLiveDraft()) $("transcript-editor").focus();
    });
    $("live-save-project-btn").addEventListener("click", saveLiveProject);
    liveStatus("idle");
  }

  function loadLiveOptions(data) {
    fillSelect($("live-language"), data.languages.map((label) => ({ value: label, label })), data.settings.language_label);
    fillSelect($("live-model"), data.live_models.map((model) => ({ value: model.id, label: model.label })), data.settings.live_model);
    const liveEngines = data.engines.map((engine) => ({
      value: engine.id, label: engine.label, disabled: !engine.available,
    }));
    fillSelect($("live-engine"), liveEngines,
      liveEngines.find((engine) => engine.value === data.settings.engine && !engine.disabled)?.value || "faster-whisper");
    fillSelect($("live-device"), [{ value: "0", label: "Default microphone" }], "0");
    api("/api/devices").then(({ audio_devices }) => {
      if (audio_devices.length) {
        fillSelect($("live-device"), audio_devices.map((device) => ({
          value: device.index, label: device.name,
        })), state.bootstrap.settings.mic_device_index);
        loadPreferences(state.bootstrap);
      }
    }).catch(() => {});
    liveStatus("idle");
  }

  function liveCommand(action) {
    if (state.liveSocket?.readyState === WebSocket.OPEN) {
      state.liveSocket.send(JSON.stringify({ action }));
    }
  }

  function acceptLiveDraft() {
    const clip = activeLiveTrack();
    if (!clip.text.trim() || state.stage === "processing") return false;
    state.media = null;
    state.lastRunInfo = "";
    state.session = {
      ...emptySession(),
      source_filename: "Live Microphone",
      selected_language_label: clip.language,
      transcript_text: clip.text,
      segments: clip.segments,
    };
    renderFile();
    $("tx-key-terms").value = state.session.key_terms;
    switchPage("transcribe");
    showNewTranscript(state.session.transcript_text, state.session.segments);
    return true;
  }

  async function saveLiveProject() {
    const track = activeLiveTrack();
    const clip = {
      name: "",
      source_filename: "Live Microphone",
      selected_language_label: track.language,
      transcript_text: track.text,
      segments: track.segments,
    };
    if (!clip.transcript_text.trim()) return;
    clip.name = await promptModal("Save Live Transcript", "Project name", "Live transcript");
    if (!clip.name) return;
    try {
      const project = await api("/api/projects", jsonPost(clip));
      loadProjects();
      showToast("Saved project: " + project.name);
    } catch (error) {
      showToast(error.message, { isError: true });
    }
  }

  function updateProjectBadge(count) {
    const badge = $("nav-projects-count");
    if (count > 0) {
      badge.textContent = String(count);
      badge.hidden = false;
    } else {
      badge.hidden = true;
    }
  }

  async function loadProjects() {
    try {
      const data = await api("/api/projects");
      state.projects = data.projects || [];
      updateProjectBadge(state.projects.length);
      renderProjects();
    } catch (err) {
      showToast(err.message, { isError: true });
    }
  }

  function renderProjects() {
    const list = $("projects-list");
    const q = ($("library-search-input").value || "").trim().toLowerCase();
    const filtered = state.projects.filter((p) => {
      if (!q) return true;
      return (
        p.name.toLowerCase().includes(q) ||
        p.source_filename.toLowerCase().includes(q) ||
        p.preview.toLowerCase().includes(q)
      );
    });

    if (!filtered.length) {
      list.innerHTML = `<div class="empty-state">${q ? "No matching projects." : "No saved projects yet."}</div>`;
      return;
    }

    list.innerHTML = "";
    for (const proj of filtered) {
      const row = document.createElement("div");
      row.className = "project-row";

      const info = document.createElement("div");
      info.className = "project-info";
      info.innerHTML = `
        <div class="project-title-line">
          <strong></strong>
          <span class="badge"></span>
        </div>
        <div class="project-meta"></div>
        <div class="project-preview"></div>
      `;
      info.querySelector("strong").textContent = proj.name;
      info.querySelector(".badge").textContent = proj.selected_language_label || "English";
      info.querySelector(".project-meta").textContent =
        `${proj.source_filename || "Manual draft"} · ${proj.word_count} words · ${proj.segment_count} segments · ${proj.saved_at.replace("T", " ").slice(0, 16)}`;
      info.querySelector(".project-preview").textContent = proj.preview || "Empty transcript";

      const actions = document.createElement("div");
      actions.className = "project-actions";

      const openBtn = document.createElement("button");
      openBtn.type = "button";
      openBtn.className = "btn btn-primary btn-sm";
      openBtn.textContent = "Open";
      openBtn.addEventListener("click", () => openSavedProject(proj.file));

      const action = (label, className, handler) => {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "btn btn-sm " + className;
        button.textContent = label;
        button.addEventListener("click", async () => {
          try {
            await handler(proj);
          } catch (error) {
            showToast(error.message, { isError: true });
          }
        });
        return button;
      };
      actions.append(openBtn, action("Rename", "btn-secondary", renameProject), action("Delete", "btn-danger", deleteProject));
      row.append(info, actions);
      list.appendChild(row);
    }
  }

  async function openSavedProject(projectFile) {
    if (state.stage === "processing") {
      showToast("Finish the current transcription first");
      return;
    }
    try {
      const project = await api("/api/projects/" + encodeURIComponent(projectFile));
      if (state.stage === "processing") return;
      if (state.session.transcript_text.trim() && (state.session.current_project_file !== projectFile || state.session.transcript_text !== project.transcript_text ||
          state.session.notes_text !== project.notes_text) &&
        !await confirmModal("Open saved project?", "Opening this project replaces the current draft.", "Open Project")) return;
      state.media = null;
      state.lastRunInfo = "";
      state.session = {
        ...emptySession(),
        ...project,
        project_name: project.name,
        current_project_file: project.file || projectFile,
      };
      $("tx-key-terms").value = state.session.key_terms;
      $("tx-language").value = state.session.selected_language_label;
      renderFile();
      switchPage("transcribe");
      showNewTranscript(state.session.transcript_text, state.session.segments);
      $("transcript-editor").focus();
    } catch (error) {
      showToast(error.message, { isError: true });
    }
  }

  function wireLibrary() {
    $("library-search-input").addEventListener("input", renderProjects);
    $("library-save-current-btn").addEventListener("click", saveCurrentAsProject);
  }

  async function renameProject(project) {
    const name = await promptModal("Rename Project", "New project name", project.name, "Rename");
    if (!name || name === project.name) return;
    const updated = await api("/api/projects/" + encodeURIComponent(project.file), {
      ...jsonPost({ name }),
      method: "PATCH",
    });
    if (state.session.current_project_file === project.file) {
      state.session.current_project_file = updated.file;
      state.session.project_name = updated.name;
      updateStageMeta();
      editorChanged();
      updateResumeLink();
    }
    await loadProjects();
    showToast("Renamed to " + updated.name);
  }

  async function deleteProject(project) {
    if (!await confirmModal("Delete saved project?", "This removes the saved copy of " + project.name + ".")) return;
    await api("/api/projects/" + encodeURIComponent(project.file), { method: "DELETE" });
    if (state.session.current_project_file === project.file) {
      state.session.current_project_file = "";
      state.session.project_name = "";
      updateStageMeta();
      editorChanged();
      updateResumeLink();
    }
    await loadProjects();
    showToast("Deleted " + project.name);
  }

  function renderVocabulary() {
    const container = $("vocab-profiles-list");
    const profiles = state.bootstrap?.vocab_profiles || {};
    const names = Object.keys(profiles).sort();
    const quickSelect = $("tx-vocab-profile");
    const selected = quickSelect.value;
    fillSelect(quickSelect, [{ value: "", label: "None selected…" },
      ...names.map((name) => ({ value: name, label: name }))], selected);

    if (!names.length) {
      container.innerHTML = `<div class="empty-state">No profiles saved yet.</div>`;
      return;
    }
    container.innerHTML = "";
    for (const name of names) {
      const row = document.createElement("div");
      row.className = "vocab-item";
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "vocab-item-btn";
      btn.textContent = name;
      btn.addEventListener("click", () => {
        $("vocab-name").value = name;
        $("vocab-terms").value = profiles[name];
      });
      const del = document.createElement("button");
      del.type = "button";
      del.className = "btn btn-ghost btn-xs";
      del.textContent = "Delete";
      del.addEventListener("click", async () => {
        const ok = await confirmModal("Delete Vocabulary Profile?", `Remove "${name}"?`);
        if (!ok) return;
        try {
          const result = await api("/api/vocab/" + encodeURIComponent(name), { method: "DELETE" });
          state.bootstrap.vocab_profiles = result.profiles;
          if ($("vocab-name").value === name) $("vocab-form").reset();
          renderVocabulary();
          showToast("Removed vocabulary profile");
        } catch (error) {
          showToast(error.message, { isError: true });
        }
      });
      row.append(btn, del);
      container.appendChild(row);
    }
  }

  function wireVocabulary() {
    $("vocab-form").addEventListener("submit", async (event) => {
      event.preventDefault();
      try {
        const result = await api("/api/vocab", jsonPost({
          name: $("vocab-name").value,
          terms: $("vocab-terms").value,
        }));
        state.bootstrap.vocab_profiles = result.profiles;
        renderVocabulary();
        showToast("Saved vocabulary profile");
      } catch (error) {
        showToast(error.message, { isError: true });
      }
    });
    $("vocab-apply-btn").addEventListener("click", () => {
      const terms = $("vocab-terms").value.trim();
      if (!terms || state.stage === "processing") return;
      $("tx-key-terms").value = terms;
      $("tx-key-terms").dispatchEvent(new Event("input"));
      switchPage("transcribe");
      showStage("intake");
      showToast("Applied vocabulary to Transcribe");
    });
  }

  function loadPreferences(data) {
    for (const [target, source] of [
      ["set-engine", "tx-engine"], ["set-quality", "tx-quality"], ["set-language", "tx-language"],
      ["set-device", "live-device"],
    ]) {
      $(target).replaceChildren(...Array.from($(source).options, (option) => option.cloneNode(true)));
    }
    const settings = data.settings;
    for (const [target, key] of [
      ["set-engine", "engine"], ["set-quality", "quality_label"], ["set-language", "language_label"],
      ["set-device", "mic_device_index"],
    ]) {
      const field = $(target);
      const option = Array.from(field.options).find((item) => item.value === settings[key] && !item.disabled);
      if (option) field.value = option.value;
      else field.selectedIndex = 0;
    }
  }

  function wirePreferences() {
    $("settings-form").addEventListener("submit", async (event) => {
      event.preventDefault();
      if (!state.bootstrap) return;
      const button = event.submitter;
      if (button) button.disabled = true;
      try {
        const { settings } = await api("/api/settings", jsonPost({
          engine: $("set-engine").value,
          quality_label: $("set-quality").value,
          language_label: $("set-language").value,
          mic_device_index: $("set-device").value,
        }));
        state.bootstrap.settings = settings;
        $("tx-engine").value = settings.engine;
        $("tx-quality").value = settings.quality_label;
        $("tx-language").value = settings.language_label;
        if (!state.liveSocket) {
          $("live-engine").value = settings.engine;
          $("live-language").value = settings.language_label;
          $("live-device").value = settings.mic_device_index;
        }
        updatePresetHint();
        showToast("Saved defaults");
      } catch (error) {
        showToast(error.message, { isError: true });
      } finally {
        if (button) button.disabled = false;
      }
    });
  }

  function wireCloudSettings() {
    const form = $("cloud-settings-form");
    const input = $("cloud-key");
    const status = $("cloud-key-status");
    const save = $("save-cloud-key");
    const remove = $("remove-cloud-key");
    let configured = false;
    let busy = false;
    const updateKey = async (options) => {
      if (busy) return;
      busy = true;
      save.disabled = remove.disabled = true;
      try {
        ({ configured } = await api("/api/cloud/key", options));
        if (options) input.value = "";
        status.textContent = configured ? "Key saved in macOS Keychain." : "No Groq key saved yet.";
      } catch (error) {
        status.textContent = error.message;
      } finally {
        status.classList.toggle("is-configured", configured && status.textContent === "Key saved in macOS Keychain.");
        save.disabled = false;
        remove.disabled = !configured;
        busy = false;
      }
    };
    refreshCloudKey = () => updateKey();
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      updateKey(jsonPost({ key: input.value }));
    });
    remove.addEventListener("click", async () => {
      if (await confirmModal("Remove the Groq key?", "Online transcription will be unavailable until you add another key.", "Remove Key")) {
        updateKey({ method: "DELETE" });
      }
    });
  }

  async function loadStorage() {
    const list = $("models-list");
    list.textContent = "Reading local storage…";
    try {
      const data = await api("/api/storage");
      $("st-user-data").textContent = data.metrics.user_data_human;
      $("st-runtime").textContent = data.metrics.runtime_human;
      $("st-models").textContent = data.metrics.models_human;
      $("st-hf-total").textContent = data.metrics.hf_total_human;

      const models = data.models || [];
      if (!models.length) {
        list.innerHTML = `<div class="empty-state">No Whisper models cached yet. Balanced (small) downloads automatically on first transcription.</div>`;
        return;
      }
      list.innerHTML = "";
      for (const m of models) {
        const row = document.createElement("div");
        row.className = "model-row";
        const meta = document.createElement("div");
        meta.className = "model-meta";
        const statusText = m.complete ? "Complete" : "Incomplete / Stub";
        meta.innerHTML = `<strong></strong><span></span>`;
        meta.querySelector("strong").textContent = `${m.label} (${m.model})`;
        meta.querySelector("span").textContent = `${m.engine} · ${m.size_human} · ${statusText}`;

        const delBtn = document.createElement("button");
        delBtn.type = "button";
        delBtn.className = "btn btn-danger btn-sm";
        delBtn.textContent = "Remove";
        delBtn.addEventListener("click", async () => {
          const ok = await confirmModal(
            "Remove Cached Model?",
            `Remove ${m.model} (${m.size_human}) from local Hugging Face cache? It will only re-download if selected later.`,
            "Remove Model"
          );
          if (!ok) return;
          delBtn.disabled = true;
          try {
            await api("/api/storage/model/" + encodeURIComponent(m.id), { method: "DELETE" });
            showToast("Removed " + m.model);
            await Promise.all([loadStorage(), refreshModelStatus()]);
          } catch (error) {
            delBtn.disabled = false;
            showToast(error.message, { isError: true });
          }
        });
        row.append(meta);
        if (m.shared) {
          meta.querySelector("span").textContent += " · Shared";
        } else {
          row.append(delBtn);
        }
        list.appendChild(row);
      }
    } catch (err) {
      list.textContent = "Storage could not be loaded.";
      showToast(err.message, { isError: true });
    }
  }

  async function refreshModelStatus() {
    try {
      const data = await api("/api/bootstrap");
      state.bootstrap.presets = data.presets;
      state.bootstrap.live_models = data.live_models;
      updatePresetHint();
    } catch {
      // The next visit can refresh the model status again.
    }
  }

  function wireFolderActions() {
    for (const [id, target] of [
      ["open-projects-folder-btn", "projects"], ["st-open-exports", "exports"],
      ["st-open-appdata", "app_data"], ["st-open-models", "models"],
    ]) {
      $(id).addEventListener("click", async () => {
        try {
          await api("/api/open-folder", jsonPost({ target }));
        } catch (error) {
          showToast(error.message, { isError: true });
        }
      });
    }
    $("st-clear-temp").addEventListener("click", async () => {
      if (!await confirmModal(
        "Clear temporary files?", "Uploaded media and audio previews will be cleared. Saved projects and exports will stay.",
        "Clear Temporary Files"
      )) return;
      const button = $("st-clear-temp");
      button.disabled = true;
      try {
        await api("/api/storage/clear-temp", { method: "POST" });
        state.media = null;
        renderFile();
        showStage(state.stage);
        await loadStorage();
        showToast("Temporary files cleared");
      } catch (error) {
        showToast(error.message, { isError: true });
      } finally {
        button.disabled = false;
      }
    });
  }

  async function init() {
    wireSidebar();
    wireLive();
    wireLibrary();
    wireVocabulary();
    wirePreferences();
    wireCloudSettings();
    wireFolderActions();
    wireUpload();
    showStage("intake");
    wireSettings();
    wireProcessing();
    wireEditor();
    wireDraft();
    $("tx-key-terms").addEventListener("input", (event) => {
      state.session.key_terms = event.target.value;
      editorChanged();
    });
    wireTools();
    wireViews();
    wireExports();
    const data = await api("/api/bootstrap");
    applyBootstrap(data);
    loadLiveOptions(data);
    loadPreferences(data);
    loadProjects();
    state.session = { ...emptySession(), ...(data.session || {}) };
    setTranscriptState(state.session.transcript_text, state.session.segments, { save: false });
    showStage("intake");
  }

  init().then(() => {
    $("app-shell").hidden = false;
    $("startup-screen").hidden = true;
  }).catch((error) => {
    $("startup-title").textContent = "Studio couldn’t start";
    $("startup-detail").textContent = error.message;
  });
})();
