function enableRemoval(entry) {
    const fields = entry.querySelector("[data-cv-entry-fields]");
    const deleteField = entry.querySelector("[data-cv-delete-field]");
    const checkbox = deleteField.querySelector('input[type="checkbox"]');
    const button = entry.querySelector("[data-toggle-cv-entry]");

    function updateRemoval() {
        fields.hidden = checkbox.checked;
        button.textContent = checkbox.checked ? "Deshacer eliminación" : "Eliminar bloque";
    }

    deleteField.hidden = true;
    button.hidden = false;
    updateRemoval();
    button.addEventListener("click", () => {
        checkbox.checked = !checkbox.checked;
        updateRemoval();
        checkbox.dispatchEvent(new Event("input", { bubbles: true }));
    });
}

const form = document.querySelector("[data-profile-form]");
const requestedSection = document.getElementById(window.location.hash.slice(1));
if (requestedSection?.matches("details[data-section]")) requestedSection.open = true;
if (form && form.querySelector('button[name="action"][value="draft"]')) {
    const status = form.querySelector("[data-save-status]");
    const version = form.elements.namedItem("version");
    const discard = form.querySelector("[data-discard]");
    let timer;
    let active;
    let dirty = false;
    let leaving = false;
    let conflict = false;

    function showStatus(message, failed = false) {
        status.setAttribute("role", failed ? "alert" : "status");
        status.textContent = message;
    }

    function updatePending(keys) {
        for (const section of form.querySelectorAll("[data-section]")) {
            const tag = section.querySelector(".profile-tag");
            const pending = keys.includes(section.dataset.section);
            tag.dataset.state = pending ? "pending" : "";
            tag.textContent = pending ? "Borrador" : tag.dataset.default;
            section.querySelector("[data-reset]").hidden = !pending;
        }
        discard.hidden = keys.length === 0;
        if (discard.hidden) discard.open = false;
    }

    async function saveDraft() {
        if (!dirty || active || conflict || leaving) return;
        dirty = false;
        const data = new FormData(form);
        data.set("action", "autosave");
        showStatus("Guardando borrador…");
        active = (async () => {
            try {
                const response = await fetch(window.location.pathname, { method: "POST", body: data });
                if (response.status === 409) {
                    conflict = true;
                    throw new Error();
                }
                if (!response.ok || response.redirected) throw new Error();
                const result = await response.json();
                version.value = result.version;
                if (!dirty) {
                    updatePending(result.pending);
                    showStatus(result.pending.length ? "Borrador guardado" : "Sin cambios pendientes");
                }
            } catch {
                dirty = true;
                showStatus(conflict
                    ? "Hay cambios en otra pestaña. Copia tus ediciones y recarga el perfil."
                    : "No se guardó el borrador. Revisa la conexión e intenta guardarlo antes de salir.", true);
            } finally {
                active = null;
            }
        })();
        await active;
        if (dirty && !conflict && status.getAttribute("role") !== "alert") saveDraft();
    }

    form.addEventListener("input", (event) => {
        if (conflict || leaving) return;
        dirty = true;
        const tag = event.target.closest("[data-section]")?.querySelector(".profile-tag");
        if (tag) {
            tag.dataset.state = "pending";
            tag.textContent = "Editando";
        }
        showStatus("Cambios sin guardar");
        clearTimeout(timer);
        timer = setTimeout(saveDraft, 700);
    });
    document.addEventListener("visibilitychange", () => {
        if (document.visibilityState === "hidden") saveDraft();
    });
    window.addEventListener("beforeunload", (event) => {
        if (!leaving && (dirty || active)) {
            event.preventDefault();
            event.returnValue = true;
        }
    });
    form.addEventListener("submit", async (event) => {
        if (conflict) {
            event.preventDefault();
            status.scrollIntoView({ block: "center" });
            return;
        }
        if (active) {
            event.preventDefault();
            clearTimeout(timer);
            await active;
            form.requestSubmit(event.submitter);
            return;
        }
        leaving = true;
        clearTimeout(timer);
    });
    window.addEventListener("pageshow", (event) => {
        if (event.persisted && !dirty) window.location.reload();
    });
}

for (const button of document.querySelectorAll("[data-add-cv-entry]")) {
    const section = button.closest("[data-cv-section]");
    const total = section.querySelector(`[name="${section.dataset.cvSection}-TOTAL_FORMS"]`);
    const entries = section.querySelector("[data-cv-entries]");
    const template = section.querySelector("[data-cv-entry-template]");

    entries.querySelectorAll("[data-cv-entry]").forEach(enableRemoval);
    button.hidden = false;
    button.addEventListener("click", () => {
        const index = Number(total.value);
        const entry = template.content.cloneNode(true);
        for (const element of entry.querySelectorAll("[id], [name], [for], [aria-describedby]")) {
            for (const attribute of ["id", "name", "for", "aria-describedby"]) {
                if (element.hasAttribute(attribute)) {
                    element.setAttribute(attribute, element.getAttribute(attribute).replaceAll("__prefix__", index));
                }
            }
        }
        const title = entry.querySelector("[data-cv-entry-title]");
        title.textContent = `${title.textContent} ${index + 1}`;
        enableRemoval(entry.querySelector("[data-cv-entry]"));
        const firstField = entry.querySelector('input:not([type="hidden"])');
        entries.append(entry);
        total.value = index + 1;
        firstField.focus();
    });
}
