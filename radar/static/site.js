// Dependency Radar report: tabs, issue-key links, and the dependency map.
(function () {
  "use strict";
  document.documentElement.classList.add("js");

  const data = JSON.parse(document.getElementById("radar-data").textContent);
  const flags = data.flags;
  const panels = Array.from(document.querySelectorAll(".panel"));
  const tabs = Array.from(document.querySelectorAll(".tabs a"));
  let cy = null;
  let pendingFocus = null;

  // ------------------------------------------------------------ tabs
  function panelFor(hash) {
    const el = hash && document.getElementById(hash.slice(1));
    if (!el) return panels[0];
    return el.classList.contains("panel") ? el : el.closest(".panel") || panels[0];
  }

  function show(hash) {
    const panel = panelFor(hash);
    panels.forEach(p => p.classList.toggle("active", p === panel));
    tabs.forEach(t => t.setAttribute("aria-selected", String(t.getAttribute("href") === "#" + panel.id)));
    if (panel.id === "map") {
      initMap();
      if (cy) { cy.resize(); if (pendingFocus) { focus(pendingFocus); pendingFocus = null; } }
    }
    if (hash && hash !== "#" + panel.id) {
      const target = document.getElementById(hash.slice(1));
      if (target) target.scrollIntoView();
    } else {
      toTop();
    }
  }

  // A tab hash (#risks) opens at the top of the page. The browser's own jump
  // to the panel's id can land after this code runs, so scroll again next tick.
  function toTop() {
    window.scrollTo(0, 0);
    setTimeout(() => window.scrollTo(0, 0), 0);
  }

  window.addEventListener("hashchange", () => show(location.hash));
  window.addEventListener("resize", () => { if (cy) cy.resize(); });
  document.addEventListener("click", e => {
    const a = e.target.closest("a.key");
    if (!a) return;
    e.preventDefault();
    pendingFocus = a.dataset.key;
    if (location.hash === "#map") show("#map"); else location.hash = "#map";
  });

  // ------------------------------------------------------------ map
  const css = name => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  const SHAPES = ["ellipse", "round-rectangle", "diamond", "hexagon", "triangle"];

  function initMap() {
    if (cy) return;
    const box = document.getElementById("cy");
    if (typeof window.cytoscape !== "function") {
      box.innerHTML = '<p style="padding:16px">The map could not load Cytoscape.js (it comes from a CDN). ' +
        "The Risks tab lists every flag with its issue keys.</p>";
      return;
    }
    const ink = css("--ink"), ink2 = css("--ink-2"), axis = css("--axis"), red = css("--critical"),
      surface = css("--surface"), lane = css("--surface-2"), muted = css("--muted");
    const domainColor = i => css("--domain-" + i);

    cy = window.cytoscape({
      container: box,
      elements: data.elements,
      layout: { name: "preset", padding: 30 },
      autoungrabify: true,
      wheelSensitivity: 0.25,
      minZoom: 0.15,
      maxZoom: 3,
      style: [
        { selector: "node.lane", style: {
          shape: "rectangle", width: n => (n.data("box") || n.data("all")).w, height: n => (n.data("box") || n.data("all")).h, "background-color": lane, "background-opacity": 0.7,
          "border-width": 0, label: "data(label)", "text-valign": "center", "text-halign": "left",
          "text-margin-x": -10, color: ink2, "font-size": 26, "font-weight": 600, events: "no", "z-index": 0 } },
        { selector: "node[!lane]", style: {
          shape: n => SHAPES[n.data("domain_index") % SHAPES.length],
          width: 18, height: 18, "background-color": n => domainColor(n.data("domain_index")),
          "border-width": 1.5, "border-color": surface,
          label: "data(label)", "font-size": 9, color: ink, "text-valign": "bottom", "text-margin-y": 3,
          "text-background-color": surface, "text-background-opacity": 0.75, "text-background-padding": 1,
          "z-index": 10 } },
        { selector: "node.flagged", style: { "border-width": 3, "border-color": red } },
        { selector: "node.big", style: { "border-width": 5, "border-style": "double", "border-color": red,
          width: 22, height: 22 } },
        { selector: "node.done", style: { opacity: 0.35 } },
        { selector: "edge", style: {
          width: 1.3, "line-color": muted, "target-arrow-color": muted, "target-arrow-shape": "triangle",
          "arrow-scale": 0.8, "curve-style": "bezier", opacity: 0.9, "z-index": 1 } },
        { selector: "edge.done", style: { opacity: 0.25 } },
        { selector: "edge.flagged", style: { width: 3, "line-color": red, "target-arrow-color": red, "z-index": 5, opacity: 1 } },
        { selector: ".faded", style: { opacity: 0.08 } },
        { selector: "node.hl", style: { "underlay-color": ink, "underlay-opacity": 0.15, "underlay-padding": 6 } },
        { selector: "node:selected", style: { "underlay-color": ink, "underlay-opacity": 0.3, "underlay-padding": 8 } },
      ],
    });
    cy.on("tap", "node[!lane]", e => select(e.target));
    cy.on("tap", e => { if (e.target === cy) clearSelection(); });
    document.getElementById("f-program").addEventListener("change", applyFilters);
    document.getElementById("f-flagged").addEventListener("change", applyFilters);
    document.getElementById("f-done").addEventListener("change", applyFilters);
    document.getElementById("f-fit").addEventListener("click", () => cy.fit(cy.elements(":visible"), 30));
    applyFilters();
  }

  function applyFilters() {
    const prog = document.getElementById("f-program").value;
    const onlyFlagged = document.getElementById("f-flagged").checked;
    const hideDone = document.getElementById("f-done").checked;
    cy.batch(() => {
      const layout = hideDone ? "open" : "all";
      cy.nodes(".lane").forEach(l => {
        const box = l.data(layout);
        l.style("display", box ? "element" : "none");
        if (box) { l.data("box", box); l.position({ x: box.x, y: box.y }); }
      });
      cy.nodes("[!lane]").forEach(n => n.position(Object.assign({}, n.data("pos_" + layout))));
      cy.nodes("[!lane]").forEach(n => {
        const d = n.data();
        const ok = (!prog || d.program === prog) && (!onlyFlagged || d.flagged) && (!hideDone || d.category !== "done");
        n.style("display", ok ? "element" : "none");
      });
      cy.edges().forEach(e => e.style("display", !onlyFlagged || e.data("flagged") ? "element" : "none"));
    });
    clearSelection();
    cy.fit(cy.elements(":visible"), 30);
  }

  function clearSelection() {
    if (!cy) return;
    cy.elements().removeClass("faded hl");
    cy.elements().unselect();
  }

  function focus(key) {
    const n = cy.getElementById(key);
    if (!n || n.empty()) {
      document.getElementById("detail").innerHTML =
        `<h2>${esc(key)}</h2><p class="muted">Not on the map: this issue has no links.</p>`;
      return;
    }
    if (n.style("display") === "none") {
      ["f-program", "f-flagged", "f-done"].forEach(id => {
        const el = document.getElementById(id);
        if (el.type === "checkbox") el.checked = false; else el.value = "";
      });
      applyFilters();
    }
    select(n);
    cy.animate({ center: { eles: n }, zoom: Math.max(cy.zoom(), 1.1) }, { duration: 250 });
  }

  const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const keyLink = k => `<a class="key" href="#map" data-key="${esc(k)}">${esc(k)}</a>`;
  const linkKeys = s => esc(s).replace(/\b[A-Z][A-Z0-9]+-\d+\b/g, k => keyLink(k));
  const fmtDate = s => s ? new Date(s + "T00:00:00Z").toLocaleDateString("en-US", { month: "short", day: "numeric", timeZone: "UTC" }) : "none";
  const signed = n => n === null || n === undefined ? "n/a" : (n > 0 ? "+" : "") + n;

  function select(n) {
    cy.elements().unselect();
    const hood = n.closedNeighborhood();
    cy.elements().not(hood).not(".lane").addClass("faded");
    hood.removeClass("faded");
    cy.nodes().removeClass("hl");
    n.select();

    const d = n.data();
    const fl = d.flags.map(id => flags[id]).filter(Boolean);
    const blockers = n.incomers("node").map(x => x.id());
    const blocks = n.outgoers("node").map(x => x.id());
    const pts = d.points === null ? "no estimate" : d.points + " pts";
    document.getElementById("detail").innerHTML = `
      <h2>${esc(d.id)}</h2>
      <p>${esc(d.summary)}</p>
      <dl>
        <dt>Squad</dt><dd>${esc(d.squad)} · ${esc(d.domain)}</dd>
        <dt>Program</dt><dd>${d.program ? esc(d.program + " " + d.program_name) : "none"}</dd>
        <dt>Status</dt><dd>${esc(d.status)} · ${esc(d.type)} · ${esc(pts)} · ${esc(d.priority)}</dd>
        <dt>Dates</dt><dd>start ${fmtDate(d.start)}, due ${fmtDate(d.due)}</dd>
        <dt>Assignee</dt><dd>${esc(d.assignee || "unassigned")}</dd>
        <dt>Blocked by</dt><dd>${blockers.length ? blockers.map(keyLink).join(", ") : "nothing"}</dd>
        <dt>Blocks</dt><dd>${blocks.length ? blocks.map(keyLink).join(", ") : "nothing"}</dd>
      </dl>
      <h3>Flags (${fl.length})</h3>
      ${fl.length ? fl.map(f => `
        <div class="flag ${esc(f.severity)}">
          <strong>${esc(f.severity)} · ${esc(f.rule)} ${esc(f.title)}</strong>${f.caused_by ? ` <span class="tag">knock-on of ${keyLink(f.caused_by)}</span>` : ""}
          <div>${linkKeys(f.reason)}</div>
          <div class="small muted">warning days ${signed(f.warning_days)}</div>
        </div>`).join("") : '<p class="muted">No flags on this issue.</p>'}
      <p class="small"><a href="#map" id="clear-sel">Clear selection</a></p>`;
    document.getElementById("clear-sel").addEventListener("click", e => {
      e.preventDefault(); clearSelection();
    });
  }

  show(location.hash);
  window.addEventListener("load", () => {
    if (location.hash && location.hash === "#" + panelFor(location.hash).id) toTop();
  });
})();
