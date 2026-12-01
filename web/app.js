(() => {

  const state = {
    stage: "intake", media: null, uploading: false, bootstrap: null, activeJobId: null,
  };

  const $ = (id) => document.getElementById(id);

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

    if (durationMs > 0) {
      setTimeout(() => {
        if (!el.matches(":focus-within")) el.remove();
      }, durationMs);
    }
  }

  function wireSidebar() {
    const setCollapsed = (closed, moveFocus = true) => {
      $("app-shell").classList.toggle("sidebar-collapsed", closed);
      $("expand-sidebar-btn").hidden = !closed;
      if (moveFocus) $(closed ? "expand-sidebar-btn" : "collapse-sidebar-btn").focus();
    };
    $("collapse-sidebar-btn").addEventListener("click", () => setCollapsed(true));
    $("expand-sidebar-btn").addEventListener("click", () => setCollapsed(false));
  }

  function showStage(stage) {
    state.stage = stage;
    const processing = stage === "processing";
    $("dropzone").hidden = processing || Boolean(state.media);
    $("source-card").hidden = processing || !state.media;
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

  async function init() {
    wireSidebar();
    wireUpload();
    showStage("intake");
  }

  init().catch((error) => showToast(error.message, { isError: true, durationMs: 0 }));
})();
