(() => {
  const print = document.querySelector("[data-print]");
  if (print) {
    print.hidden = false;
    print.addEventListener("click", () => window.print());
  }
  const clock = document.querySelector("[data-clock]");
  if (!clock) return;
  const toggle = clock.querySelector("[data-toggle]");
  const reset = clock.querySelector("[data-reset]");
  const display = clock.querySelector("[role=timer]");
  let elapsed = 0;
  let started;
  let timer;

  function tick() {
    const seconds = Math.floor((elapsed + Date.now() - started) / 1000);
    display.textContent = [Math.floor(seconds / 60), seconds % 60]
      .map(value => String(value).padStart(2, "0")).join(":");
  }
  function stop() {
    clearInterval(timer);
    timer = null;
  }
  toggle.addEventListener("click", () => {
    if (timer) {
      tick();
      elapsed += Date.now() - started;
      stop();
      toggle.textContent = "Continuar";
    } else {
      started = Date.now();
      timer = setInterval(tick, 250);
      toggle.textContent = "Pausar";
      reset.hidden = false;
    }
  });
  reset.addEventListener("click", () => {
    stop();
    elapsed = 0;
    display.textContent = "00:00";
    toggle.textContent = "Iniciar cronómetro";
    reset.hidden = true;
  });
  clock.hidden = false;

  const form = document.querySelector("[data-practice-answer]");
  const answer = form.elements.answer;
  const revisit = form.elements.revisit;
  function warnIfEdited(event) {
    if (answer.value === answer.defaultValue && revisit.checked === revisit.defaultChecked) return;
    event.preventDefault();
    event.returnValue = true;
  }
  window.addEventListener("pageshow", () => window.addEventListener("beforeunload", warnIfEdited));
  form.addEventListener("submit", () => window.removeEventListener("beforeunload", warnIfEdited));
})();
