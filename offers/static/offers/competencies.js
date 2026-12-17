const addSkill = document.querySelector("[data-add-skill]");
const totalSkills = document.querySelector('[name="skills-TOTAL_FORMS"]');
const maxSkills = document.querySelector('[name="skills-MAX_NUM_FORMS"]');
const skillList = document.querySelector("[data-skills]");
const skillTemplate = document.querySelector("[data-new-skill]");

function updateSkillControls() {
    addSkill.hidden = Number(totalSkills.value) >= Number(maxSkills.value);
    for (const remove of skillList.querySelectorAll(".skill-remove")) {
        remove.hidden = Number(totalSkills.value) === 1;
    }
}

addSkill.addEventListener("click", () => {
    const index = Number(totalSkills.value);
    const fragment = skillTemplate.content.cloneNode(true);
    for (const element of fragment.querySelectorAll("[id], [name], [for], [aria-describedby]")) {
        for (const attr of ["id", "name", "for", "aria-describedby"]) {
            if (element.hasAttribute(attr)) {
                element.setAttribute(attr, element.getAttribute(attr).replaceAll("__prefix__", index));
            }
        }
    }
    const legend = fragment.querySelector("legend");
    legend.textContent = legend.textContent.replace("__number__", index + 1);
    const first = fragment.querySelector("input");
    skillList.append(fragment);
    totalSkills.value = index + 1;
    updateSkillControls();
    first.focus();
});
updateSkillControls();
