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
        note.className = "warn";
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
    const chosen = draft.filter(([name]) => name === "datasets").map(([, value]) => value);
    for (const [name, value] of draft) {
      if (name === "datasets") continue;
      const field = form.elements[name];
      if (!field) continue;
      if (field instanceof RadioNodeList) for (const one of field) one.checked = one.value === value && !one.disabled;
      else field.value = value;
    }
    if (chosen.length) for (const box of all("[name=datasets]", form)) box.checked = chosen.includes(box.value);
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
  const priced = ["mode", "start", "end", "top_n", "source", "datasets", "depth", "budget_usd"];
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

// Tables that can be sorted by clicking a column name.
for (const table of all("table[data-sort]")) {
  const heads = all("th", table);
  const body = table.tBodies[0];
  const value = (row, index) => {
    const cell = row.cells[index];
    return cell.dataset.value === undefined ? cell.textContent.trim() : Number(cell.dataset.value);
  };
  heads.forEach((head, index) => {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = head.textContent;
    button.title = table.dataset.sortHint;
    head.replaceChildren(button);
    button.addEventListener("click", () => {
      const now = head.getAttribute("aria-sort");
      const words = typeof value(body.rows[0], index) === "string";
      const down = now ? now === "ascending" : !words && index !== 0;
      for (const other of heads) other.removeAttribute("aria-sort");
      head.setAttribute("aria-sort", down ? "descending" : "ascending");
      const rows = [...body.rows].sort((a, b) => {
        const [x, y] = [value(a, index), value(b, index)];
        const order = words ? x.localeCompare(y, document.documentElement.lang) : x - y;
        return down ? -order : order;
      });
      body.append(...rows);
    });
  });
}

// The report: point at a statement to see its quotes, or at a quote to see what rests on it.
const beside = matchMedia("(min-width: 72rem)");
for (const problem of all("[data-problem]")) {
  const margin = problem.querySelector(".margin");
  const quotes = new Map(all("[data-quote]", problem).map((quote) => [quote.dataset.quote, quote]));
  const claims = all("[data-cites]", problem).map((node) => ({ node, cites: node.dataset.cites.split(" ").filter(Boolean) }));
  if (!margin) continue;
  const clear = () => {
    problem.classList.remove("focus");
    for (const quote of quotes.values()) quote.classList.remove("hit");
    for (const { node } of claims) node.classList.remove("cited");
  };
  const reach = (quote) => {
    const top = quote.offsetTop - margin.offsetTop;
    if (top < margin.scrollTop || top + quote.offsetHeight > margin.scrollTop + margin.clientHeight) margin.scrollTo({ top: Math.max(top - 48, 0) });
  };
  const show = (cites) => {
    clear();
    const hits = cites.map((id) => quotes.get(id)).filter(Boolean);
    if (!hits.length) return;
    problem.classList.add("focus");
    for (const quote of hits) quote.classList.add("hit");
    if (beside.matches) reach(hits.reduce((a, b) => (a.offsetTop < b.offsetTop ? a : b)));
  };
  for (const { node, cites } of claims) {
    node.addEventListener("pointerenter", (event) => event.pointerType === "mouse" && beside.matches && show(cites));
    node.addEventListener("pointerleave", clear);
    node.addEventListener("focusin", () => show(cites));
    node.addEventListener("focusout", clear);
    for (const link of all(".ref", node)) {
      link.addEventListener("click", (event) => {
        const quote = quotes.get(link.hash.split("-").pop());
        if (!beside.matches || !quote) return;
        event.preventDefault();
        reach(quote);
      });
    }
  }
  for (const [id, quote] of quotes) {
    const mark = () => {
      clear();
      for (const { node, cites } of claims) node.classList.toggle("cited", cites.includes(id));
    };
    quote.addEventListener("pointerenter", (event) => event.pointerType === "mouse" && mark());
    quote.addEventListener("pointerleave", clear);
  }
}

// The value of a column in a chart follows the pointer. The same values are in the table below the chart.
const tip = document.createElement("div");
tip.className = "tip";
tip.hidden = true;
for (const chart of all(".trend svg")) {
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

// Show in the list of contents which part is being read.
const links = new Map(all(".index a").map((link) => [link.hash.slice(1), link]));
if (links.size) {
  const parts = [...links.keys()].map((id) => document.getElementById(id)).filter(Boolean);
  const mark = () => {
    const passed = parts.filter((part) => part.getBoundingClientRect().top < innerHeight * 0.3);
    const current = passed.at(-1) || parts[0];
    for (const [id, link] of links) {
      if (id === current.id) link.setAttribute("aria-current", "true");
      else link.removeAttribute("aria-current");
    }
  };
  addEventListener("scroll", () => requestAnimationFrame(mark), { passive: true });
  mark();
}
