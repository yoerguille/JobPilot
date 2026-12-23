(() => {
  const menu = document.getElementById("menu");
  const opener = document.querySelector(".jp-menu");
  const narrow = matchMedia("(max-width: 1000px)");

  // Use native form navigation so validation, CSRF, redirects and errors stay intact.
  const loadingStatus = document.querySelector(".jp-loading-status");
  let pending = null;
  function resetLoading() {
    if (!pending) return;
    const {button, label, timer} = pending;
    clearTimeout(timer);
    button.disabled = false;
    button.removeAttribute("aria-busy");
    button.replaceChildren(...label);
    loadingStatus.textContent = "";
    loadingStatus.classList.remove("is-slow");
    pending = null;
  }

  document.addEventListener("submit", event => {
    const button = event.submitter;
    if (event.defaultPrevented) return;
    if (pending && (pending.button.form === event.target || button?.dataset.loading)) {
      event.preventDefault();
      return;
    }
    if (!button?.dataset.loading) return;

    // Disabling a named submitter before serialization would drop its action.
    event.target.addEventListener("formdata", () => {
      const label = [...button.childNodes];
      button.disabled = true;
      button.setAttribute("aria-busy", "true");
      button.textContent = button.dataset.loading;
      loadingStatus.textContent = button.dataset.loading;
      const timer = setTimeout(() => {
        loadingStatus.textContent = "Seguimos trabajando. No hace falta volver a pulsar.";
        loadingStatus.classList.add("is-slow");
      }, 8000);
      pending = {button, label, timer};
    }, {once: true});
  });
  window.addEventListener("pageshow", resetLoading);
  window.navigation?.addEventListener("navigateerror", resetLoading);

  function toggleMenu(open) {
    document.body.classList.toggle("menu-open", open);
    opener.setAttribute("aria-expanded", String(open));
    for (const selector of [".jp-main", ".jp-top", ".jp-bottom"]) {
      document.querySelector(selector).inert = open;
    }
    if (open) menu.querySelector(".jp-close").focus();
    else if (narrow.matches) opener.focus();
  }

  opener.addEventListener("click", event => {
    event.preventDefault();
    toggleMenu(true);
  });
  for (const link of document.querySelectorAll(".jp-close, .jp-veil")) {
    link.addEventListener("click", event => {
      event.preventDefault();
      toggleMenu(false);
    });
  }
  window.addEventListener("keydown", event => {
    if (event.key === "Escape" && document.body.classList.contains("menu-open")) toggleMenu(false);
  });
  narrow.addEventListener("change", () => toggleMenu(false));
  window.addEventListener("pageshow", event => {
    if (event.persisted && document.body.classList.contains("menu-open")) toggleMenu(false);
  });

  // Keep the full form in the DOM, including draft fields in inactive sections.
  const tabs = document.querySelector("[data-tabs]");
  if (tabs) {
    const links = Array.from(tabs.querySelectorAll("a"));
    const panels = document.querySelectorAll("[data-panel]");
    const guided = tabs.hasAttribute("data-flow");
    const invalid = document.querySelector(guided
      ? "[data-panel] .errorlist, [data-panel] [role=alert]"
      : ".errorlist, [data-state=error], [data-panel] [role=alert]");
    if (guided) {
      tabs.addEventListener("click", event => {
        if (event.target.closest('[aria-disabled="true"]')) event.preventDefault();
      });
    }
    function activate(initial) {
      const target = document.getElementById(location.hash.slice(1));
      const key = (initial && invalid?.closest("[data-panel]")?.dataset.panel)
        || target?.closest("[data-panel]")?.dataset.panel || location.hash.slice(1);
      const active = links.find(link => link.hash === "#" + key)
        || links.find(link => link.hash === "#" + document.querySelector("[data-default]")?.dataset.panel)
        || links[0];
      for (const link of links) {
        if (link === active) link.setAttribute("aria-current", guided ? "step" : "page");
        else link.removeAttribute("aria-current");
        if (guided) {
          link.classList.toggle("is-past", links.indexOf(link) < links.indexOf(active));
          // Guide new applications through the fit step while keeping saved CV links usable.
          if (link.hasAttribute("data-after-fit") && active.hash === "#resumen") {
            link.setAttribute("aria-disabled", "true");
          } else link.removeAttribute("aria-disabled");
        }
      }
      for (const panel of panels) panel.hidden = !panel.dataset.panel.split(" ").includes(active.hash.slice(1));
      if (target?.matches("details[data-section]")) {
        target.open = true;
        target.scrollIntoView();
      } else if (guided && (!initial || location.hash)) {
        if (!initial) active.focus({preventScroll: true});
        if (target && target.dataset.panel !== key) target.scrollIntoView({block: "start"});
        else window.scrollTo(0, 0);
      } else if (!initial || location.hash) {
        tabs.scrollIntoView({block: "start"});
      }
    }
    activate(true);
    window.addEventListener("hashchange", () => activate(false));
  }

  const filter = document.querySelector(".jp-filter");
  if (filter) {
    const normal = text => text.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
    const results = [...document.querySelectorAll("[data-result]")];
    const input = filter.querySelector("input");
    const mode = filter.querySelector("[data-mode]");
    const fit = filter.querySelector("[data-fit]");
    const order = filter.querySelector("[data-order]");
    const verdict = item => item.querySelector("[data-verdict]")?.dataset.verdict || "none";
    const rank = item => ({apply: 3, check: 2, low_priority: 1})[verdict(item)] || 0;
    if (mode) {
      for (const label of new Set(results.map(item => item.dataset.modality))) {
        mode.add(new Option(label, label));
      }
      if (!results.some(item => item.dataset.pay)) order.querySelector('[value="pay"]').disabled = true;
    }
    function refresh() {
      if (fit) {
        const choices = new Set([...fit.options].map(option => option.value));
        for (const badge of document.querySelectorAll("[data-result] [data-verdict]")) {
          const key = badge.dataset.verdict;
          if (!key || choices.has(key)) continue;
          choices.add(key);
          fit.add(new Option(badge.textContent.trim(), key));
        }
      }
      const terms = normal(input.value.trim()).split(/\s+/);
      let count = 0;
      for (const result of results) {
        const name = normal(result.querySelector("h2, h3").textContent + " " + result.querySelector("p").textContent);
        result.hidden = !terms.every(term => name.includes(term))
          || Boolean(mode?.value && result.dataset.modality !== mode.value)
          || Boolean(fit?.value && verdict(result) !== fit.value);
        if (!result.hidden) count++;
      }
      if (order && results.length) {
        const sorted = results.slice();
        if (order.value === "fit") sorted.sort((a, b) => rank(b) - rank(a));
        if (order.value === "pay") sorted.sort((a, b) => Number(b.dataset.pay) - Number(a.dataset.pay));
        const container = results[0].parentNode;
        const current = container.querySelectorAll("[data-result]");
        if (sorted.some((item, index) => item !== current[index])) {
          container.append(...sorted);
        }
      }
      for (const column of document.querySelectorAll(".jp-board > section")) {
        column.querySelector(".jp-badge").textContent = column.querySelectorAll("[data-result]:not([hidden])").length;
      }
      filter.querySelector("span").textContent = input.value || mode?.value || fit?.value ? count + " de " + results.length : "";
    }
    filter.hidden = false;
    filter.addEventListener("input", refresh);
    document.addEventListener("fits-updated", refresh);
    window.addEventListener("pageshow", refresh);
  }

  const labels = document.getElementById("editor-labels");
  if (labels) {
    const editor = document.querySelector(".jp-editor form");
    const sheet = document.querySelector(".jp-preview .cv-sheet");
    const fields = Object.entries(JSON.parse(labels.textContent));
    const pdf = document.querySelector(".jp-preview iframe");
    const open = document.querySelector("[data-open-pdf]");
    const fallback = document.querySelector("[data-preview-text]");
    const status = document.querySelector("[data-preview-status]");
    let timer, controller, url;
    async function render(data) {
      controller = new AbortController();
      const {signal} = controller;
      data.set("action", "render_ai_cv");
      for (const key of ["answer", "review_token", "example"]) data.delete(key);
      try {
        const response = await fetch(editor.action, {method: "POST", body: data, signal});
        if (!response.ok || response.headers.get("Content-Type") !== "application/pdf") throw Error();
        const blob = await response.blob();
        if (signal.aborted) return;
        if (url) URL.revokeObjectURL(url);
        else if (navigator.pdfViewerEnabled !== false) fallback.open = false;
        url = URL.createObjectURL(blob);
        open.href = url;
        open.hidden = false;
        if (navigator.pdfViewerEnabled !== false) {
          pdf.src = url + "#view=FitH&toolbar=0";
          pdf.hidden = false;
        }
        status.textContent = "PDF actualizado";
      } catch {
        if (signal.aborted) return;
        status.textContent = "Revisa las secciones visibles y vuelve a actualizar.";
        pdf.hidden = true;
        fallback.open = true;
        editor.querySelector('[value="preview_ai_cv"]').hidden = false;
      }
    }
    function preview() {
      clearTimeout(timer);
      controller?.abort();
      if (editor.closest("[data-panel]").hidden) return;
      const data = new FormData(editor);
      status.textContent = "Actualizando PDF…";
      open.hidden = true;
      timer = setTimeout(() => render(data), 550);
      const hidden = data.getAll("hidden_sections");
      const first = data.get("focus") === "auto" ? data.get("suggested_first") : data.get("focus");
      const order = ["headline", "summary", first, "projects", "skills", "experience", "education", "languages"];
      fields.sort(([a], [b]) => order.indexOf(a) - order.indexOf(b));
      sheet.querySelectorAll(".cv-headline, section").forEach(element => element.remove());
      for (const [name, title] of fields) {
        const text = editor.elements.namedItem(name).value.trim();
        if (!text || hidden.includes(name)) continue;
        const paragraph = document.createElement("p");
        paragraph.textContent = text;
        if (name === "headline") {
          paragraph.className = "cv-headline";
          sheet.querySelector("h2").after(paragraph);
        } else {
          const section = document.createElement("section");
          const heading = document.createElement("h3");
          heading.textContent = title;
          paragraph.className = "cv-description";
          section.append(heading, paragraph);
          sheet.append(section);
        }
      }
    }
    // Enter in a headline must not submit the first button and regenerate the draft.
    editor.elements.namedItem("headline").addEventListener("keydown", event => {
      if (event.key === "Enter") event.preventDefault();
    });
    editor.addEventListener("input", event => {
      if (!["example", "answer", "language", "length"].includes(event.target.name)) preview();
    });
    window.addEventListener("pageshow", preview);
    window.addEventListener("hashchange", preview);
    editor.querySelector('[value="preview_ai_cv"]').hidden = true;
  }
})();
