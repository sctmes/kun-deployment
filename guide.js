const tools = document.querySelector("#tools");
const steps = [...document.querySelectorAll("[data-step]")];
const links = [...document.querySelectorAll(".top nav a")];
const status = document.querySelector("#copy-state");

function select(step) {
  if (tools.dataset.active === step) return;
  tools.dataset.active = step;
  status.textContent = "";
  for (const link of links) {
    if (link.hash === "#" + step) link.setAttribute("aria-current", "step");
    else link.removeAttribute("aria-current");
  }
}

// Follow the closest section above the reading line. At the bottom, allow
// the short help section to become active without a large blank footer.
let pending = false;
function follow() {
  if (pending) return;
  pending = true;
  requestAnimationFrame(() => {
    pending = false;
    const line = Math.min(230, innerHeight * 0.32);
    let current = steps[0];
    for (const step of steps) if (step.getBoundingClientRect().top <= line) current = step;
    if (scrollY > 0 && scrollY + innerHeight >= document.documentElement.scrollHeight - 2 && steps.at(-1).getBoundingClientRect().top <= innerHeight * 0.4) current = steps.at(-1);
    select(current.dataset.step);
  });
}
addEventListener("scroll", follow, {passive: true});
addEventListener("resize", follow);
for (const link of links) link.addEventListener("click", () => select(link.hash.slice(1)));
follow();

document.addEventListener("click", async event => {
  const button = event.target.closest("button[data-copy]");
  if (!button) return;
  const source = document.getElementById(button.dataset.copy);
  if (!source) return;
  const command = source.value ?? source.textContent;
  const state = button.closest(".tool-pane").querySelector("[data-copy-state]") ?? status;
  try {
    await navigator.clipboard.writeText(command);
    state.textContent = "已复制";
    button.textContent = "已复制";
    setTimeout(() => { button.textContent = "复制"; }, 1500);
  } catch {
    if (source.select) source.select();
    else {
      const range = document.createRange();
      range.selectNodeContents(source);
      getSelection().removeAllRanges();
      getSelection().addRange(range);
    }
    state.textContent = "命令已选中，按 Ctrl+C 复制。";
  }
});

const toggle = document.querySelector("#toggle-tools");
toggle.addEventListener("click", () => {
  const open = tools.classList.toggle("open");
  toggle.textContent = open ? "收起命令" : "展开命令";
  toggle.setAttribute("aria-expanded", String(open));
});
