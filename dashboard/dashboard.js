"use strict";
/* Probe unknown-quality installed videos only when they scroll into view. */
const pending = document.querySelectorAll("td[data-quality-url]");
const inspect = async (cell) => {
  const url = cell.dataset.qualityUrl;
  delete cell.dataset.qualityUrl;
  try {
    const response = await fetch(url, {credentials: "same-origin", cache: "no-store"});
    if (!response.ok) throw new Error("Quality lookup failed");
    const data = await response.json();
    cell.textContent = data.installed ? data.quality : "Not installed";
    cell.classList.remove("waiting");
  } catch (_) {
    cell.textContent = "Quality unavailable";
  }
};
if ("IntersectionObserver" in window) {
  const observer = new IntersectionObserver((entries) => {
    for (const entry of entries) {
      if (entry.isIntersecting) {
        observer.unobserve(entry.target);
        inspect(entry.target);
      }
    }
  }, {rootMargin: "160px"});
  pending.forEach((cell) => observer.observe(cell));
} else {
  pending.forEach((cell) => inspect(cell));
}

/* Right-click a player without changing normal RugbyPass navigation. */
let playerMenu;
function closePlayerMenu() {
  if (playerMenu) playerMenu.remove();
  playerMenu = null;
}
document.addEventListener("contextmenu", (event) => {
  const target = event.target.closest("[data-player-edit]");
  if (!target) return;
  event.preventDefault();
  closePlayerMenu();
  const menu = document.createElement("div");
  menu.className = "player-context-menu";
  menu.setAttribute("role", "menu");
  const edit = document.createElement("a");
  edit.href = target.dataset.playerEdit;
  edit.textContent = "Edit player";
  menu.append(edit);
  if (target.href !== edit.href) {
    const external = document.createElement("a");
    external.href = target.href;
    external.target = "_blank";
    external.rel = "noopener noreferrer";
    external.textContent = "Open RugbyPass profile";
    menu.append(external);
  }
  const refresh = document.createElement("a");
  refresh.href = edit.href + "#refresh";
  refresh.textContent = "Refresh player metadata";
  menu.append(refresh);
  document.body.append(menu);
  playerMenu = menu;
  menu.style.left = Math.max(0, Math.min(event.clientX, innerWidth - menu.offsetWidth)) + "px";
  menu.style.top = Math.max(0, Math.min(event.clientY, innerHeight - menu.offsetHeight)) + "px";
  edit.focus();
});
document.addEventListener("click", (event) => {
  if (playerMenu && !playerMenu.contains(event.target)) closePlayerMenu();
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") closePlayerMenu();
});
window.addEventListener("scroll", closePlayerMenu);
