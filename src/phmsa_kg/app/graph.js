// Draws the records behind an answer and the links between them. The data is plain text from the graph database:
// it is only ever set as text, never as HTML. The same data always gives the same picture.

const SVG = "http://www.w3.org/2000/svg";
const KINDS = {
  operator: "Pipeline operator", risk: "Risk score", incident: "Incident", case: "Enforcement case",
  rule: "Federal safety rule", cause: "Cause", mileage: "Miles of pipe", group: "Group of similar operators",
  order: "Final order",
};
const MEANS = { risk: "The project’s own estimate from past incidents and cases. A higher score means inspect sooner." };
const LINKS_SHOWN = 8;
const drawn = new WeakMap();

const svg = (name, attributes = {}, text) => {
  const element = document.createElementNS(SVG, name);
  for (const [key, value] of Object.entries(attributes)) element.setAttribute(key, value);
  if (text !== undefined) element.textContent = text;
  return element;
};
const html = (name, className, text) => {
  const element = document.createElement(name);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
};

function shape(kind, ranked) {
  if (kind === "question") return svg("rect", { x: -46, y: -16, width: 92, height: 32, rx: 16 });
  if (kind === "operator") return svg("circle", { r: ranked ? 19 : 12 });
  if (kind === "risk") return svg("path", { d: "M0-19L19 0L0 19L-19 0Z" });
  if (kind === "incident") return svg("path", { d: "M0-12L12 9L-12 9Z", "stroke-linejoin": "round" });
  if (kind === "case") return svg("rect", { x: -9, y: -9, width: 18, height: 18 });
  if (kind === "rule") return svg("rect", { x: -28, y: -11, width: 56, height: 22, rx: 4 });
  return svg("circle", { r: 9 });
}
const styleOf = (kind) => (["question", "operator", "risk", "incident", "case", "rule"].includes(kind) ? kind : "other");
const reach = (node) => ({ question: 58, operator: node.rank ? 40 : 30, risk: 24, rule: 32 })[node.kind] ?? 17;

function lines(name) {  // a long name on two lines
  const words = name.split(" ");
  const out = [""];
  for (const word of words) {
    if (out[out.length - 1] && (out[out.length - 1] + " " + word).length > 17) out.push(word);
    else out[out.length - 1] = (out[out.length - 1] + " " + word).trim();
  }
  return out.length > 2 ? [out[0], out[1] + "…"] : out;
}

const wide = (node) => (node.kind === "operator" ? 70 : reach(node));  // half the width with the name under it
const low = (node) => (node.kind === "operator" ? (node.rank ? 56 : 48) : node.kind === "question" ? 26 : 20);  // how far it goes below its middle

function apart(places, strength, down = false) {  // push records that touch away from each other
  for (let i = 0; i < places.length; i += 1) {
    for (let j = i + 1; j < places.length; j += 1) {
      const a = places[i], b = places[j];
      const dx = b.x - a.x, dy = b.y - a.y;
      const overX = wide(a.node) + wide(b.node) + 6 - Math.abs(dx);
      const overY = (dy > 0 ? low(a.node) + 20 : low(b.node) + 20) + 4 - Math.abs(dy);
      if (overX <= 0 || overY <= 0) continue;
      const [sx, sy] = overX < overY && !down ? [Math.sign(dx || 1) * overX, 0] : [0, Math.sign(dy || 1) * overY];
      const fixedA = a.node.kind === "question", fixedB = b.node.kind === "question";
      const shareA = fixedA ? 0 : fixedB ? 1 : 0.5;
      a.x -= sx * strength * shareA; a.y -= sy * strength * shareA;
      b.x += sx * strength * (1 - shareA); b.y += sy * strength * (1 - shareA);
    }
  }
}

function layout(nodes, edges, width) {
  const near = new Map(nodes.map((node) => [node.id, []]));
  for (const edge of edges) { near.get(edge.source).push(edge.target); near.get(edge.target).push(edge.source); }
  const at = new Map(), ring = nodes.filter((node) => near.get(node.id).includes("question"));
  nodes.forEach((node, i) => at.set(node.id, { node, x: 0, y: 0, n: near.get(node.id).length, i }));
  ring.forEach((node, i) => {  // what the question leads to stands around it, in order
    const angle = -Math.PI / 2 + (i * 2 * Math.PI) / ring.length;
    Object.assign(at.get(node.id), { x: Math.cos(angle) * 150, y: Math.sin(angle) * 150 });
  });
  nodes.forEach((node, i) => {  // everything else starts beside what it is linked to
    const p = at.get(node.id);
    if (node.kind === "question" || ring.includes(node)) return;
    const around = near.get(node.id).map((id) => at.get(id)).filter((q) => q.x || q.y);
    const x = around.reduce((sum, q) => sum + q.x, 0) / (around.length || 1);
    const y = around.reduce((sum, q) => sum + q.y, 0) / (around.length || 1);
    const angle = i * 2.399963;
    Object.assign(p, { x: x * 1.45 + Math.cos(angle) * 40, y: y * 1.45 + Math.sin(angle) * 40 });
  });
  const places = [...at.values()], links = edges.map((edge) => [at.get(edge.source), at.get(edge.target)]);
  const steps = 380;
  for (let step = 0; step < steps; step += 1) {
    const heat = 1 - step / steps;
    for (const p of places) { p.fx = -p.x * 0.012; p.fy = -p.y * 0.012; }
    for (let i = 0; i < places.length; i += 1) {
      for (let j = i + 1; j < places.length; j += 1) {
        const a = places[i], b = places[j], dx = a.x - b.x, dy = a.y - b.y;
        const far2 = Math.max(60, dx * dx + dy * dy), push = (a.n > 2 && b.n > 2 ? 5200 : 2300) / far2 / Math.sqrt(far2);
        a.fx += dx * push; a.fy += dy * push; b.fx -= dx * push; b.fy -= dy * push;
      }
    }
    for (const [a, b] of links) {
      const dx = b.x - a.x, dy = b.y - a.y, far = Math.max(1, Math.hypot(dx, dy));
      const rest = Math.min(a.n, b.n) === 1 ? 52 : 92;
      const pull = ((far - rest) / far) * (Math.min(a.n, b.n) === 1 ? 0.6 : 0.16);
      const shareA = b.n / (a.n + b.n);
      a.fx += dx * pull * shareA; a.fy += dy * pull * shareA; b.fx -= dx * pull * (1 - shareA); b.fy -= dy * pull * (1 - shareA);
    }
    for (const p of places) {
      if (p.node.kind === "question") { p.x = 0; p.y = 0; continue; }
      const size = Math.hypot(p.fx, p.fy), most = 2 + 24 * heat, scale = size > most ? most / size : 1;
      p.x += p.fx * scale; p.y += p.fy * scale;
    }
    if (step > steps * 0.4) apart(places, 0.35);
  }
  const box = () => ({  // the picture's edges, names included
    left: Math.min(...places.map((p) => p.x - wide(p.node))), right: Math.max(...places.map((p) => p.x + wide(p.node))),
    top: Math.min(...places.map((p) => p.y - 22)), bottom: Math.max(...places.map((p) => p.y + low(p.node))),
  });
  for (let pass = 0; pass < 14; pass += 1) {  // fill the width, then separate what that brought together
    const edge = box(), across = (width - 16) / (edge.right - edge.left);
    if (across < 1 || pass === 0) for (const p of places) p.x *= Math.min(across, 1.5);
    for (let i = 0; i < 6; i += 1) apart(places, 0.5);
  }
  const whole = box(), middle = (whole.left + whole.right) / 2;
  for (const p of places) p.x -= middle;
  for (let pass = 0; pass < 40; pass += 1) {  // inside the frame, and still apart
    for (const p of places) {
      const most = width / 2 - wide(p.node) - 3;
      p.x = Math.max(-most, Math.min(most, p.x));
    }
    if (pass < 39) apart(places, pass % 2 ? 0.5 : 0.8, width < 480);
  }
  const edge = box();
  return { at, top: edge.top - 10, height: Math.max(240, edge.bottom - edge.top + 22) };
}

function build(root, data) {
  root.replaceChildren();
  let all = false, chosen = null, width = 0;
  const byId = new Map(data.nodes.map((node) => [node.id, node]));
  const hidden = data.nodes.filter((node) => !node.main).length;
  const key = html("div", "key"), card = html("div", "card");
  card.setAttribute("aria-live", "polite");
  const stage = svg("svg", { class: "stage", role: "group", "aria-label": "The records behind this answer and how they are linked" });
  root.append(key, stage, card);

  const used = new Set(data.nodes.map((node) => node.kind));
  for (const kind of Object.keys(KINDS)) {
    if (!used.has(kind)) continue;
    const item = html("span"), icon = svg("svg", { viewBox: "-20 -20 40 40", "aria-hidden": "true" });
    const mark = svg("g", { class: `mark ${styleOf(kind)}` });
    const drawnShape = shape(kind, true);
    drawnShape.classList.add("shape");
    if (kind === "rule") drawnShape.setAttribute("transform", "scale(0.66)");
    mark.append(drawnShape); icon.append(mark); item.append(icon, KINDS[kind]); key.append(item);
  }
  if (hidden) {
    const more = html("button", "more");
    more.type = "button";
    const label = () => { more.textContent = all ? "Show the main records" : `Show all ${data.nodes.length - 1} records`; };
    more.addEventListener("click", () => { all = !all; chosen = null; label(); draw(); });
    label(); key.append(more);
  }

  function show(id) {
    chosen = chosen === id ? null : id;
    const near = new Set([chosen]);
    for (const edge of data.edges) {
      if (edge.source === chosen) near.add(edge.target);
      if (edge.target === chosen) near.add(edge.source);
    }
    for (const element of stage.querySelectorAll(".node")) {
      element.classList.toggle("dim", Boolean(chosen) && !near.has(element.dataset.id));
      element.classList.toggle("chosen", element.dataset.id === chosen);
    }
    for (const element of stage.querySelectorAll(".pipe")) {
      const lit = Boolean(chosen) && [element.dataset.source, element.dataset.target].includes(chosen);
      element.classList.toggle("lit", lit);
      element.classList.toggle("dim", Boolean(chosen) && !lit);
    }
    describe();
  }

  function describe() {
    card.replaceChildren();
    const node = chosen && byId.get(chosen);
    if (!node) {
      card.append(html("p", "", "Click a record to see what it says and what it is linked to. The picture holds up to 20 records from each search."));
      return;
    }
    card.append(html("h4", "", node.kind === "question" ? node.title : `${KINDS[node.kind]}: ${node.title}`));
    if (node.kind === "question") card.append(html("p", "", "The lines lead to the records the answer rests on."));
    if (MEANS[node.kind]) card.append(html("p", "", MEANS[node.kind]));
    if (node.facts.length) {
      const facts = html("dl");
      for (const [name, value] of node.facts) {
        const pair = html("div");
        pair.append(html("dt", "", name), html("dd", "", value));
        facts.append(pair);
      }
      card.append(facts);
    }
    if (node.link) {
      const line = html("p"), link = html("a", "", "Read the rule on eCFR.gov");
      link.href = node.link; link.target = "_blank"; link.rel = "noopener noreferrer";
      line.append(link); card.append(line);
    }
    const links = data.edges.filter((edge) => (edge.source === chosen || edge.target === chosen)
      && edge.source !== "question" && edge.target !== "question");
    if (links.length && node.kind !== "question") {
      const list = html("ul");
      for (const edge of links.slice(0, LINKS_SHOWN)) {
        const out = edge.source === chosen, other = byId.get(out ? edge.target : edge.source);
        const item = html("li"), go = html("button", "", out ? `${edge.says} ${other.title}` : `${other.title} ${edge.says} this`);
        go.type = "button";
        go.addEventListener("click", () => { if (!other.main && !all) { root.querySelector(".more")?.click(); } show(other.id); });
        item.append(go); list.append(item);
      }
      if (links.length > LINKS_SHOWN) list.append(html("li", "", `and ${links.length - LINKS_SHOWN} more`));
      card.append(list);
    }
  }

  function draw() {
    const nodes = data.nodes.filter((node) => all || node.main), ids = new Set(nodes.map((node) => node.id));
    const edges = data.edges.filter((edge) => ids.has(edge.source) && ids.has(edge.target));
    width = Math.max(300, root.clientWidth || 640);
    const { at, top, height } = layout(nodes, edges, width);
    stage.replaceChildren();
    stage.setAttribute("viewBox", `${-width / 2} ${top} ${width} ${height}`);
    stage.setAttribute("height", height);
    for (const edge of edges) {
      const a = at.get(edge.source), b = at.get(edge.target);
      const pipe = svg("line", { x1: a.x, y1: a.y, x2: b.x, y2: b.y, class: edge.source === "question" ? "pipe asked" : "pipe" });
      pipe.dataset.source = edge.source; pipe.dataset.target = edge.target;
      stage.append(pipe);
    }
    for (const node of nodes) {
      const { x, y } = at.get(node.id), title = node.kind === "question" ? node.title : `${KINDS[node.kind]}: ${node.title}`;
      const group = svg("g", { class: `node ${styleOf(node.kind)}`, transform: `translate(${x} ${y})`, tabindex: 0, role: "button", "aria-label": title });
      group.dataset.id = node.id;
      const mark = shape(node.kind, node.rank);
      mark.classList.add("shape");
      group.append(svg("title", {}, title), mark);
      if (node.kind === "question") group.append(svg("text", { y: 4, class: "light" }, "Question"));
      if (node.kind === "rule") group.append(svg("text", { y: 4, class: "light" }, node.title.replace("Rule ", "")));
      if (node.kind === "risk") group.append(svg("text", { y: 4 }, node.title.replace("Risk score ", "")));
      if (node.kind === "operator") {
        if (node.rank) group.append(svg("text", { y: 5, style: "font-size:16px;font-weight:800" }, node.rank));
        lines(node.title).forEach((line, i) => group.append(svg("text", { y: (node.rank ? 34 : 27) + i * 13, class: "halo" }, line)));
      }
      group.addEventListener("click", () => show(node.id));
      group.addEventListener("keydown", (event) => {
        if (event.key === "Enter" || event.key === " ") { event.preventDefault(); show(node.id); }
      });
      stage.append(group);
    }
    const keep = chosen; chosen = null;
    if (keep && ids.has(keep)) show(keep); else describe();
  }

  draw();
  let waiting = 0;
  const watcher = new ResizeObserver(() => {
    if (Math.abs(root.clientWidth - width) < 24) return;
    clearTimeout(waiting); waiting = setTimeout(draw, 120);
  });
  watcher.observe(root);
  return () => { clearTimeout(waiting); watcher.disconnect(); };
}

export default function ({ data, parentElement }) {
  const root = parentElement.querySelector(".graph");
  const text = JSON.stringify(data), before = drawn.get(root);
  if (!before || before.text !== text) {
    before?.stop();
    drawn.set(root, { text, stop: build(root, data) });
  }
  return () => { drawn.get(root)?.stop(); drawn.delete(root); };
}
