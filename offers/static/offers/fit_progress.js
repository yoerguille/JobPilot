// Refresh only assessment fragments. Leave unsaved search criteria and focus alone.
(() => {
  const progress = document.getElementById("fit-progress");
  if (!progress || Number(progress.dataset.active) === 0) return;

  const refresh = async () => {
    try {
      if (document.visibilityState === "visible") {
        const response = await fetch(window.location.href, { cache: "no-store" });
        if (response.redirected) return;
        if (response.ok) {
          const page = new DOMParser().parseFromString(await response.text(), "text/html");
          const next = page.getElementById("fit-progress");
          if (!next) return;
          if (progress.textContent !== next.textContent) progress.replaceChildren(...next.childNodes);
          progress.dataset.active = next.dataset.active;
          for (const card of document.querySelectorAll("[data-fit-result]")) {
            if (card.querySelector('[aria-busy="true"]')) continue;
            const replacement = page.getElementById(card.id);
            if (replacement && card.textContent !== replacement.textContent) {
              card.replaceChildren(...replacement.childNodes);
            }
          }
          document.dispatchEvent(new Event("fits-updated"));
          if (Number(next.dataset.active) === 0) return;
        }
      }
    } catch {
      // A temporary connection failure does not stop the server's work.
    }
    window.setTimeout(refresh, 8000);
  };
  window.setTimeout(refresh, 8000);
})();
