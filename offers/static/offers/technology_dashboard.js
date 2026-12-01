document.getElementById("copy-list")?.addEventListener("click", async () => {
    const names = Array.from(document.querySelectorAll("[data-technology]"), node => node.textContent);
    const status = document.getElementById("copy-status");
    try {
        await navigator.clipboard.writeText(names.join("\n"));
        status.textContent = "Lista copiada.";
    } catch {
        const field = document.createElement("textarea");
        field.readOnly = true;
        field.value = names.join("\n");
        status.replaceChildren("Selecciona y copia la lista: ", field);
        field.select();
    }
});
