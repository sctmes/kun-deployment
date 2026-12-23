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
    state.textContent = "";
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
document.addEventListener("click", event => {
  const help = event.target.closest('a[href="#witness"], a[href="#first-start-help"]');
  if (!help) return;
  tools.classList.remove("open");
  toggle.textContent = "展开命令";
  toggle.setAttribute("aria-expanded", "false");
  select("help");
  if (help.hash === "#first-start-help") {
    const target = document.getElementById("first-start-help");
    target.focus({preventScroll:true});
  }
});
toggle.addEventListener("click", () => {
  const open = tools.classList.toggle("open");
  toggle.textContent = open ? "收起命令" : "展开命令";
  toggle.setAttribute("aria-expanded", String(open));
});

document.addEventListener("click", event => {
  if (event.target.id !== "save-offline") return;
  const site = document.getElementById("site");
  const node = document.getElementById("node");
  const heading = document.querySelector("#install h2");
  const lines = [
    "KUN 离线装机单",
    site.selectedOptions[0].textContent.trim() + " / " + node.selectedOptions[0].textContent.trim(),
    "安装包：" + document.getElementById("site-archive").textContent.trim(),
    "安装方式：" + (document.getElementById("new-site").checked ? "新站首装，或按维护者指引进行的整站清库重建" : "普通安装（不自动接管）"),
    document.getElementById("maintenance-password").textContent.trim(),
    "", heading.textContent.trim(),
    document.querySelector("#install .warning").textContent.trim(),
    document.getElementById("install-network").textContent.trim(),
    "",
  ];
  const printable = id => {
    const element = document.getElementById(id).cloneNode(true);
    for (const br of element.querySelectorAll("br")) br.replaceWith(" · ");
    return element.textContent.trim();
  };
  const steps = document.querySelectorAll("#install ol li");
  const command = id => document.getElementById(id).textContent.trim();
  const groups = [[], ["server-ip"], ["live-password"], ["install-node"]];
  steps.forEach((step, index) => {
    lines.push((index + 1) + ". " + step.textContent.trim(), "");
    if (index === 0) lines.push(printable("laptop-network"), "");
    for (const id of groups[index]) lines.push(command(id), "");
  });
  lines.push(document.querySelector("#check h2").textContent.trim());
  document.querySelectorAll("#check ol li").forEach(step => lines.push(step.textContent.trim(), ""));
  lines.push(document.querySelector("#check > p:last-of-type").textContent.trim(), "",
    "KUN 就绪检查：" + command("ready-url"),
    printable("business-network"), "",
    document.querySelector("#help h2").textContent.trim());
  document.querySelectorAll("#help .help-item").forEach(item => {
    lines.push(item.querySelector("h3").textContent.trim(),
      ...[...item.querySelectorAll("p, li")].map(entry => entry.textContent.trim()), "");
  });
  const url = URL.createObjectURL(new Blob(["\ufeff", lines.join("\n").replace(/\r?\n/g, "\r\n")], {type:"text/plain;charset=utf-8"}));
  const link = document.createElement("a");
  link.href = url;
  link.download = site.value + "-" + node.value + "-装机单.txt";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});
