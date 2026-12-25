// رسم النسب. النصوص تُرسم على canvas أو عبر textContent، فلا يُفسَّر ما فيها كـ HTML.
"use strict";

const box = document.getElementById("graph");
const state = document.getElementById("graph-state");
const detail = document.getElementById("graph-detail");

const STYLE = {
  source: ["#dcefe4", "#2f7a55", "مصدر"],
  target: ["#dbe6f7", "#3564a8", "هدف"],
  transformation: ["#ffffff", "#66767f", "تحويل"],
  mapplet: ["#efe5f6", "#7c4d9e", "Mapplet"],
  port: ["#ffffff", "#66767f", "منفذ"],
  condition: ["#fdf1d6", "#a87514", "شرط"],
  lookup: ["#dcefe4", "#2f7a55", "Lookup"],
  seed: ["#cfe8ee", "#0b6477", "اختيارك"],
  field: ["#ffffff", "#66767f", "جدول أو حقل"],
  missing: ["#fbe9e7", "#a3271f", "ناقص أو غير محلول"],
  fixed: ["#e4eaed", "#46555e", "ثابت أو معامل أو قيمة مولّدة"],
};
const GROUPS = {
  unresolved: "missing", unconnected: "missing", sql: "missing",
  constant: "fixed", parameter: "fixed", system: "fixed", sequence: "fixed",
  generated: "fixed", state: "fixed", procedure: "fixed", opaque: "condition",
};

const styleOf = (node) => (node.missing ? "missing" : (GROUPS[node.kind] ?? node.kind));
const MIN_READABLE_ZOOM = 0.55;
const MAX_START_ZOOM = 1.2;
const CHARACTER_WIDTH = 7.9; // خط monospace بحجم 13

const shorten = (text) => (text.length > 34 ? `${text.slice(0, 32)}…` : text);

function legend(groups) {
  document.getElementById("graph-legend").replaceChildren(
    ...groups.map((group) => {
      const item = document.createElement("li");
      item.className = `key-${group}`;
      item.textContent = STYLE[group][2];
      return item;
    }),
  );
}

function showDetail(data) {
  const [title, info, code] = detail.children;
  title.textContent = data.full;
  info.textContent = [data.type, data.place].filter(Boolean).join(" · ");
  code.textContent = data.expression ?? "";
  code.hidden = !data.expression;
  detail.hidden = false;
}

function draw({ nodes, edges }) {
  const cy = cytoscape({
    container: box,
    minZoom: 0.1,
    maxZoom: 3,
    elements: [
      ...nodes.map((node) => ({
        data: {
          ...node,
          full: node.label,
          label: shorten(node.label),
          group: styleOf(node),
          width: Math.max(30, shorten(node.label).length * CHARACTER_WIDTH),
        },
      })),
      ...edges.map((edge, index) => ({ data: { ...edge, id: `e${index}`, label: edge.count || "" } })),
    ],
    style: [
      {
        selector: "node",
        style: {
          label: "data(label)", shape: "round-rectangle", width: "data(width)", height: 26, padding: 9,
          "text-valign": "center", "font-size": 13, "font-family": "monospace", color: "#17232b",
          "border-width": 1.5,
        },
      },
      ...Object.entries(STYLE).map(([group, [fill, line]]) => ({
        selector: `node[group = "${group}"]`,
        style: { "background-color": fill, "border-color": line },
      })),
      {
        selector: "edge",
        style: {
          width: 1.5, "line-color": "#83939c", "target-arrow-color": "#83939c",
          "target-arrow-shape": "triangle", "curve-style": "bezier", label: "data(label)",
          "font-size": 11, color: "#55656f", "text-background-color": "#ffffff",
          "text-background-opacity": 1, "text-background-padding": 2,
        },
      },
      { selector: 'edge[kind = "control"], edge[kind = "call"]', style: { "line-style": "dashed" } },
      { selector: ".faded", style: { opacity: 0.2 } },
      { selector: "node:selected", style: { "border-width": 4 } },
    ],
    layout: { name: "dagre", rankDir: "LR", nodeSep: 18, rankSep: 70 },
  });
  cy.on("select", "node", ({ target }) => {
    const related = target.union(target.predecessors()).union(target.successors());
    cy.elements().addClass("faded");
    related.removeClass("faded");
    showDetail(target.data());
  });
  cy.on("unselect", "node", () => {
    cy.elements().removeClass("faded");
    detail.hidden = true;
  });
  const center = () => ({ x: cy.width() / 2, y: cy.height() / 2 });
  const actions = {
    in: () => cy.zoom({ level: cy.zoom() * 1.3, renderedPosition: center() }),
    out: () => cy.zoom({ level: cy.zoom() / 1.3, renderedPosition: center() }),
    fit: () => cy.fit(undefined, 20),
  };
  for (const button of document.querySelectorAll("[data-graph]")) {
    button.addEventListener("click", actions[button.dataset.graph]);
  }
  if (cy.zoom() < MIN_READABLE_ZOOM) {
    // رسم كبير أو شاشة صغيرة: ابدأ من الهدف أو الاختيار بحجم مقروء، وزر الملاءمة يعرض الكل.
    const target = cy.nodes('[group = "target"], [group = "seed"]');
    cy.zoom(0.8);
    const start = target.nonempty() ? target.first() : cy.nodes().last();
    cy.center(start);
    const side = start.outgoers().nonempty() ? -1 : 1; // نحو الحافة التي لا يمتد منها الرسم
    cy.panBy({ x: side * (cy.width() / 2 - start.renderedOuterWidth() / 2 - 20), y: 0 });
  }
  if (cy.zoom() > MAX_START_ZOOM) {
    cy.zoom(MAX_START_ZOOM);
    cy.center();
  }
  box.dataset.nodes = cy.nodes().length; // تنتظره الاختبارات
  return cy;
}

async function load() {
  if (!box) return;
  try {
    const response = await fetch(box.dataset.url, { headers: { Accept: "application/json" } });
    if (!response.ok || response.redirected) throw new Error(String(response.status));
    const data = await response.json();
    if (!data.nodes.length) {
      state.textContent = "لا توجد عناصر لرسمها.";
      return;
    }
    legend([...new Set(data.nodes.map(styleOf))].filter((group) => STYLE[group]));
    window.lineageGraph = draw(data);
    state.hidden = true;
  } catch {
    state.textContent = "تعذر تحميل الرسم. حدّث الصفحة وحاول مرة أخرى.";
    state.className = "danger-text";
  }
}

load();
