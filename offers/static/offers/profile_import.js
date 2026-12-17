const review = document.querySelector("[data-review]");
if (review) {
    const choices = [...review.querySelectorAll('input[name="selected"]')];
    const available = choices.filter(box => !box.hasAttribute("data-protected"));
    const toggle = review.querySelector("[data-toggle]");
    const all = toggle.querySelector("input");
    const count = review.querySelector("[data-count]");
    const accept = review.querySelector('[value="accept"]');
    const reject = review.querySelector('[value="reject"]');

    function updateSelection() {
        const selected = choices.filter(box => box.checked).length;
        const eligible = available.filter(box => box.checked).length;
        all.checked = eligible > 0 && eligible === available.length;
        all.indeterminate = eligible > 0 && eligible < available.length;
        count.textContent = `${selected} seleccionadas · ${eligible} para añadir`;
        accept.disabled = !eligible || selected !== eligible;
        reject.disabled = !selected;
    }

    toggle.hidden = !available.length;
    all.addEventListener("change", () => {
        for (const box of choices) box.checked = all.checked && available.includes(box);
    });
    review.addEventListener("change", updateSelection);
    window.addEventListener("pageshow", updateSelection);
    updateSelection();
}
