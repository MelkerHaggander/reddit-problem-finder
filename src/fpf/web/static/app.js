// Small additions to pages that also work without this file: live status, live price, uploads and highlighting.
"use strict";

const all = (selector, root = document) => [...root.querySelectorAll(selector)];
const wait = (ms) => new Promise((done) => setTimeout(done, ms));

for (const node of all("[data-js-only]")) node.hidden = false;
for (const node of all("[data-js-closed]")) node.open = false;

// Replace a part of the page until the work behind it is finished, then load the whole page again.
async function follow(box) {
  const say = document.querySelector("[data-say]");
  let shown = "";
  let failed = 0;
  for (;;) {
    await wait(document.hidden ? 5000 : 1200);
    let answer;
    try {
      answer = await fetch(box.dataset.poll, { cache: "no-store" });
      if (!answer.ok) throw new Error(String(answer.status));
    } catch {
      failed += 1;
      if (failed === 4) {
        const note = document.createElement("p");
        note.className = "alert";
        note.textContent = box.dataset.lost;
        box.prepend(note);
        shown = "";
      }
      continue;
    }
    failed = 0;
    const html = await answer.text();
    if (answer.headers.get("X-Active") === "0") return location.reload();
    if (html === shown || box.querySelector("details.confirm[open]")) continue;
    shown = html;
    box.innerHTML = html;
    const step = box.querySelector(".now .step");
    if (say && step && say.textContent !== step.textContent) say.textContent = step.textContent;
    // The analysis gets its proper name once it has been planned.
    const heading = document.querySelector("h1");
    const title = box.querySelector("[data-title]")?.dataset.title;
    if (title && heading.textContent !== title) {
      document.title = document.title.replace(heading.textContent, title);
      heading.textContent = title;
    }
  }
}
for (const box of all("[data-poll]")) follow(box);

// New analysis: keep what was typed if the user leaves the page to import a file, and keep the price up to date.
const form = document.querySelector("form[data-draft]");
if (form) {
  const store = "draft";
  const typed = () => [...new FormData(form)].filter(([name]) => name !== "consent");
  const keep = () => sessionStorage.setItem(store, JSON.stringify(typed()));
  const draft = JSON.parse(sessionStorage.getItem(store) || "[]");
  if (draft.length && !form.dataset.errors && !location.search) {
    const ticked = ["datasets", "sources"];
    for (const [name, value] of draft) {
      if (ticked.includes(name)) continue;
      const field = form.elements[name];
      if (!field) continue;
      if (field instanceof RadioNodeList) for (const one of field) one.checked = one.value === value && !one.disabled;
      else field.value = value;
    }
    for (const name of ticked) {
      const chosen = draft.filter(([other]) => other === name).map(([, value]) => value);
      if (!chosen.length) continue;
      for (const box of all(`[type=checkbox][name=${name}]`, form)) box.checked = chosen.includes(box.value) && !box.disabled;
    }
  }
  const panel = document.getElementById("estimate");
  let turn = 0;
  const price = async () => {
    const mine = (turn += 1);
    await wait(350);
    if (mine !== turn) return;
    const body = new URLSearchParams(typed());
    try {
      const answer = await fetch("/estimate", { method: "POST", body });
      const html = await answer.text();
      if (mine !== turn || !answer.ok) return;
      const open = panel.querySelector("details")?.open;
      panel.innerHTML = html;
      if (open && panel.querySelector("details")) panel.querySelector("details").open = true;
    } catch {
      // The price stays as it was. Starting the analysis checks everything again.
    }
  };
  const priced = ["mode", "period", "start", "end", "top_n", "source", "datasets", "depth", "budget_usd"];
  form.addEventListener("input", (event) => {
    keep();
    if (priced.includes(event.target.name)) price();
  });
  form.addEventListener("submit", () => {
    keep();
    form.querySelector(".primary").disabled = true;
  });
  addEventListener("pageshow", () => (form.querySelector(".primary").disabled = false));
  price();
} else if (document.querySelector("[data-poll*='/analyses/'], .report")) {
  sessionStorage.removeItem("draft");
}

// Files are sent one by one as they are, so that even very large files need little memory.
const upload = document.querySelector("form[data-upload]");
if (upload) {
  const picker = document.getElementById("files");
  const status = upload.querySelector("[data-status]");
  const send = (file, tell) =>
    new Promise((done, fail) => {
      const request = new XMLHttpRequest();
      request.open("POST", "/data/upload");
      request.responseType = "json";
      request.upload.onprogress = (event) => event.lengthComputable && tell(event.loaded / event.total);
      request.onload = () => (request.status === 200 ? done(request.response.id) : fail(new Error(request.response?.error || upload.dataset.failed)));
      request.onerror = () => fail(new Error(upload.dataset.failed));
      request.send(file);
    });
  upload.addEventListener("submit", async (event) => {
    const files = [...picker.files];
    if (!files.length || !document.getElementById("rights").checked) return;
    event.preventDefault();
    const button = upload.querySelector(".primary");
    button.disabled = true;
    try {
      for (const file of files) {
        const id = await send(file, (share) => {
          status.textContent = upload.dataset.sending.replace("{name}", file.name).replace("{percent}", String(Math.round(share * 100)));
        });
        const field = document.createElement("input");
        field.type = "hidden";
        field.name = "upload";
        field.value = `${id}:${file.name}`;
        upload.append(field);
      }
      HTMLFormElement.prototype.submit.call(upload);
    } catch (problem) {
      status.textContent = problem.message;
      status.className = "error";
      button.disabled = false;
      for (const field of all("[name=upload]", upload)) field.remove();
    }
  });
}

// The overview can be read in three orders. The rows move to their new places, so the eye can follow them.
const ranking = document.querySelector("table[data-orders]");
if (ranking) {
  const body = ranking.tBodies[0];
  const buttons = all("[data-sort]");
  const calm = matchMedia("(prefers-reduced-motion: reduce)");
  all("tr", body).forEach((row, index) => (row.style.viewTransitionName = `row-${index}`));
  for (const button of buttons) {
    button.addEventListener("click", () => {
      const key = button.dataset.sort;
      const down = key === "rank" ? 1 : -1;
      const move = () => {
        for (const other of buttons) other.setAttribute("aria-pressed", String(other === button));
        const first = (row) => Number(row.dataset.rank);
        body.append(...[...body.rows].sort((a, b) => down * (a.dataset[key] - b.dataset[key]) || first(a) - first(b)));
      };
      if (document.startViewTransition && !calm.matches) document.startViewTransition(move);
      else move();
    });
  }
}

// A quote and the dot of the person who wrote it light up together.
for (const chapter of all(".chapter")) {
  const dots = all(".portrait > :first-child .dot", chapter);
  for (const quote of all("[data-person]", chapter)) {
    const dot = dots[Number(quote.dataset.person)];
    if (!dot) continue;
    const light = (on) => () => [dot, quote.querySelector(".dot")].forEach((one) => one.classList.toggle("on", on));
    quote.addEventListener("pointerenter", light(true));
    quote.addEventListener("pointerleave", light(false));
  }
}

// A link to a quote opens the list that the quote is in.
const reveal = () => {
  const target = location.hash && document.getElementById(decodeURIComponent(location.hash.slice(1)));
  const list = target && target.closest("details.more:not([open])");
  if (!list) return;
  list.open = true;
  target.scrollIntoView();
};
addEventListener("hashchange", reveal);
reveal();

// The value of a column in a chart follows the pointer. The same values are in the table below the chart.
const tip = document.createElement("div");
tip.className = "tip";
tip.hidden = true;
for (const chart of all(".chart svg")) {
  chart.addEventListener("pointermove", (event) => {
    const column = event.target.closest("[data-tip]");
    tip.hidden = !column;
    if (!column) return;
    if (!tip.isConnected) document.body.append(tip);
    tip.textContent = column.dataset.tip;
    const left = Math.min(event.clientX + 12, innerWidth - tip.offsetWidth - 8);
    tip.style.left = `${left}px`;
    tip.style.top = `${event.clientY - 36}px`;
  });
  chart.addEventListener("pointerleave", () => (tip.hidden = true));
}

// The bar above the report says which part is being read, and opens the list of all parts.
const contents = document.querySelector(".contents");
if (contents) {
  const now = contents.querySelector("[data-now]");
  const label = now.textContent;
  const links = new Map(all("a", contents).map((link) => [link.hash.slice(1), link]));
  const parts = [...links.keys()].map((id) => document.getElementById(id)).filter(Boolean);
  const mark = () => {
    const current = parts.filter((part) => part.getBoundingClientRect().top < innerHeight * 0.35).at(-1);
    for (const [id, link] of links) {
      if (id === current?.id) link.setAttribute("aria-current", "true");
      else link.removeAttribute("aria-current");
    }
    const link = current && links.get(current.id);
    now.replaceChildren(...(link ? [...link.cloneNode(true).childNodes] : [label]));
  };
  addEventListener("scroll", () => requestAnimationFrame(mark), { passive: true });
  mark();
  // The bar takes over the title and the download when they have scrolled out of view.
  const bar = contents.closest(".local");
  const early = ([seen]) => bar.classList.toggle("early", seen.isIntersecting);
  new IntersectionObserver(early, { rootMargin: "-56px 0px 0px" }).observe(document.querySelector(".report > header"));
  contents.addEventListener("click", (event) => event.target.closest("a") && (contents.open = false));
}

// What floats over the page closes when the user goes on with something else.
const floating = "details:is(.above, .confirm, .contents)[open]";
for (const kind of ["click", "focusin"]) {
  document.addEventListener(kind, (event) => {
    for (const box of all(floating)) if (!box.contains(event.target)) box.open = false;
  });
}
document.addEventListener("keydown", (event) => {
  const box = event.key === "Escape" && document.querySelector(floating);
  if (!box) return;
  box.open = false;
  box.querySelector("summary").focus();
});

// What is folded away belongs to the report, so on paper it is shown.
let folded = [];
addEventListener("beforeprint", () => {
  folded = all(".report .fact .more:not([open])");
  for (const part of folded) part.open = true;
});
addEventListener("afterprint", () => {
  for (const part of folded) part.open = false;
});
