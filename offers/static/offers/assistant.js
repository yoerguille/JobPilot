(() => {
  function showLatest(panel) {
    const history = panel.querySelector("[data-history]");
    if (!history) return;
    const answer = history.lastElementChild.querySelector("[data-answer]");
    history.scrollTop = answer.getBoundingClientRect().top - history.getBoundingClientRect().top + history.scrollTop - 12;
  }

  const initial = document.getElementById("asistente");
  if (!initial) return;
  showLatest(initial);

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
    input.readOnly = true;
    form.setAttribute("aria-busy", "true");
    form.querySelectorAll("button").forEach(button => button.disabled = true);
    status.textContent = "JobPilot está preparando la respuesta…";
    try {
      const response = await fetch(form.getAttribute("action"), {
        method: "POST", body: data, headers: {"X-JobPilot-Panel": "assistant"},
      });
      if (response.status === 409) {
        status.textContent = "La valoración ha cambiado. Vuelve a abrir el encaje de esta oferta.";
        return;
      }
      if (!response.ok || response.redirected) throw new Error();
      const page = new DOMParser().parseFromString(await response.text(), "text/html");
      const next = page.getElementById("asistente");
      if (!next) throw new Error();
      const editor = next.querySelector("textarea");
      if (shortcut) editor.value = input.value;
      panel.replaceWith(next);
      showLatest(next);
      editor.focus({preventScroll: true});
      if (!next.querySelector('[role="alert"]')) {
        next.querySelector("[data-progress]").textContent = "Respuesta recibida.";
      }
      next.scrollIntoView({block: "nearest"});
    } catch {
      status.textContent = "No se pudo mostrar la respuesta. Revisa la conversación antes de volver a enviar.";
    } finally {
      input.readOnly = false;
      form.removeAttribute("aria-busy");
      form.querySelectorAll("button").forEach(button => button.disabled = false);
    }
  });
})();
