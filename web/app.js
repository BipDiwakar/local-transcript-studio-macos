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

  async function init() {
    wireSidebar();
  }

  init().catch((error) => showToast(error.message, { isError: true, durationMs: 0 }));
})();
