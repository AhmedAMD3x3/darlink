// Small helpers only. Every page also works with JavaScript turned off.
const filters = document.querySelector("details.filterbox");
if (filters && matchMedia("(max-width: 900px)").matches) filters.open = false;

const roles = document.querySelectorAll("input[name=role]");
const agentOnly = ["agency_name", "license_no"].map((id) => document.getElementById(id)).filter(Boolean);
function showAgentFields() {
  const agent = document.querySelector("input[name=role][value=agent]").checked;
  agentOnly.forEach((input) => { input.parentElement.hidden = !agent; });
}
if (roles.length && agentOnly.length) {
  roles.forEach((role) => role.addEventListener("change", showAgentFields));
  showAgentFields();
}

document.querySelectorAll("[data-print]").forEach((button) => button.addEventListener("click", () => window.print()));
