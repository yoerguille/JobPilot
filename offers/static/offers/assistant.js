(() => {
  function showLatest(panel) {
    const history = panel.querySelector("[data-history]");
    if (!history || history.children.length < 2) return;
    const turn = history.lastElementChild;
    const answer = turn.querySelector("[data-answer]") || turn;
    history.scrollTop = answer.getBoundingClientRect().top - history.getBoundingClientRect().top + history.scrollTop - 12;
  }

  const dock = document.querySelector(".jp-chat-dock");
  if (!dock) return;
  const launcher = dock.querySelector("summary");
  dock.querySelector("[data-minimize]").hidden = false;
  function minimize() {
    dock.open = false;
    launcher.focus({preventScroll: true});
  }
  dock.addEventListener("toggle", () => {
    if (!dock.open) return;
    launcher.classList.remove("has-reply");
    launcher.setAttribute("aria-label", "Asistente de la oferta");
    showLatest(dock);
    if (matchMedia("(pointer: fine)").matches) dock.querySelector("textarea").focus({preventScroll: true});
  });
  dock.addEventListener("click", event => {
    if (event.target.closest("[data-minimize]")) minimize();
  });
  dock.addEventListener("keydown", event => {
    if (event.key === "Escape") minimize();
    if (event.key === "Enter" && event.target.matches("textarea") && !event.shiftKey && !event.isComposing
        && matchMedia("(pointer: fine)").matches) {
      event.preventDefault();
      event.target.form.requestSubmit();
    }
  });
  if (location.hash === "#asistente") dock.open = true;

  // Replace only the chat, keeping unsaved CV edits and fit clarifications intact.
  document.addEventListener("submit", async (event) => {
    const form = event.target;
    if (!form.matches("[data-chat]")) return;
    event.preventDefault();
    if (form.getAttribute("aria-busy") === "true") return;
    const panel = form.closest("#asistente");
    const data = new FormData(form);
    const shortcut = event.submitter?.name === "shortcut";
    if (shortcut) data.set("shortcut", event.submitter.value);
    const status = form.querySelector("[data-progress]");
    const input = form.elements.question;
    const history = panel.querySelector("[data-history]");
    const turn = document.createElement("li");
    const message = document.createElement("div");
    message.className = "jp-mine";
    message.textContent = shortcut ? event.submitter.textContent : input.value.trim();
    if (message.textContent) {
      turn.append(message);
      history.append(turn);
      history.scrollTop = history.scrollHeight;
    }
    input.readOnly = true;
    form.setAttribute("aria-busy", "true");
    form.querySelectorAll("button").forEach(button => button.disabled = true);
    status.textContent = "JobPilot está preparando la respuesta…";
    try {
      const response = await fetch(form.getAttribute("action"), {
        method: "POST", body: data, headers: {"X-JobPilot-Panel": "assistant"},
      });
      if (response.status === 409) {
        status.textContent = "No se pudo recuperar el anuncio. Vuelve a abrir la oferta.";
        return;
      }
      if (!response.ok || response.redirected) throw new Error();
      const page = new DOMParser().parseFromString(await response.text(), "text/html");
      const next = page.getElementById("asistente");
      if (!next) throw new Error();
      const editor = next.querySelector("textarea");
      if (shortcut) editor.value = input.value;
      next.querySelector("[data-minimize]").hidden = false;
      const restoreFocus = dock.open && (panel.contains(document.activeElement) || document.activeElement === document.body);
      panel.replaceWith(next);
      if (dock.open) showLatest(next);
      if (restoreFocus) editor.focus({preventScroll: true});
      if (!next.querySelector('[role="alert"]')) {
        next.querySelector("[data-progress]").textContent = "Respuesta recibida.";
        if (!dock.open) {
          launcher.classList.add("has-reply");
          launcher.setAttribute("aria-label", "Asistente de la oferta, respuesta recibida");
        }
      }
    } catch {
      status.textContent = "No se pudo mostrar la respuesta. Revisa la conversación antes de volver a enviar.";
    } finally {
      turn.remove();
      input.readOnly = false;
      form.removeAttribute("aria-busy");
      form.querySelectorAll("button").forEach(button => button.disabled = false);
    }
  });
})();
