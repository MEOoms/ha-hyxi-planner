/*
 * HYXI Energieplanner - tijdlijnkaart.
 *
 * Toont het plan van sensor.hyxi_energieplanner_plan: een balk met de geplande
 * acties en daaronder prijs, zon en verbruik, en laadtoestand op een gedeelde
 * tijdas. Geen afhankelijkheden.
 *
 *   type: custom:hyxi-planner-card
 *   entity: sensor.hyxi_energieplanner_plan   # optioneel
 *   title: Plan                               # optioneel, leeg = geen titel
 *   hours: 48                                 # optioneel, hoeveel uur tonen
 */

const ACTIONS = {
  laden_uit_net: { label: "Laden", color: "#3b82f6" },
  ontladen_naar_net: { label: "Ontladen", color: "#f97316" },
  vasthouden: { label: "Vasthouden", color: "#94a3b8" },
  eigen_verbruik: { label: "Eigen verbruik", color: "#22c55e" },
};

const COLORS = {
  price: "#a855f7",
  pv: "#f59e0b",
  load: "#64748b",
  soc: "#10b981",
};

const DAYS = ["zo", "ma", "di", "wo", "do", "vr", "za"];
const QUARTER_MS = 15 * 60 * 1000;

const fmt = (value, digits = 1) =>
  Number(value).toLocaleString("nl-NL", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });

const two = (n) => String(n).padStart(2, "0");
const hhmm = (d) => `${two(d.getHours())}:${two(d.getMinutes())}`;

function duration(ms) {
  const minutes = Math.round(ms / 60000);
  const h = Math.floor(minutes / 60);
  const m = minutes % 60;
  if (h && m) return `${h} u ${m} min`;
  if (h) return `${h} u`;
  return `${m} min`;
}

/** Opeenvolgende kwartieren met dezelfde actie samenvoegen tot blokken. */
function blocks(rows) {
  const out = [];
  for (const row of rows) {
    const last = out[out.length - 1];
    if (last && last.action === row.actie && last.end === row.t) {
      last.end = row.t + QUARTER_MS;
      last.rows.push(row);
    } else {
      out.push({ action: row.actie, start: row.t, end: row.t + QUARTER_MS, rows: [row] });
    }
  }
  for (const b of out) {
    const watts = b.rows.map((r) => Math.abs(r.batterij_w));
    b.avgKw = watts.reduce((a, v) => a + v, 0) / watts.length / 1000;
    b.kwh = (b.avgKw * (b.end - b.start)) / 3600000;
  }
  return out;
}

function blockText(b) {
  const name = (ACTIONS[b.action] || { label: b.action }).label;
  const time = duration(b.end - b.start);
  if (b.action === "laden_uit_net" || b.action === "ontladen_naar_net") {
    return `${name} · ${fmt(b.avgKw)} kW · ${time}`;
  }
  return `${name} · ${time}`;
}

/** Kortere labels voor smalle blokken, van lang naar kort. */
function shortTexts(b) {
  const time = duration(b.end - b.start);
  if (b.action === "laden_uit_net" || b.action === "ontladen_naar_net") {
    return [`${fmt(b.avgKw)} kW · ${time}`, `${fmt(b.avgKw)} kW`];
  }
  if (b.action === "vasthouden") return [`Vasthouden`, `Vast`];
  return [`Eigen verbruik`];
}

class HyxiPlannerCard extends HTMLElement {
  setConfig(config) {
    this._config = {
      entity: "sensor.hyxi_energieplanner_plan",
      title: "Plan",
      hours: 48,
      ...config,
    };
    this._key = null;
    if (!this.shadowRoot) {
      this.attachShadow({ mode: "open" });
      this._observer = new ResizeObserver(() => this._render(true));
      this._observer.observe(this);
    }
  }

  // De plan-sensor: de ingestelde, of anders een sensor die eindigt op
  // hyxi_energieplanner_plan (bijvoorbeeld met een ruimtenaam ervoor).
  _planState() {
    const hass = this._hass;
    if (!hass) return undefined;
    const direct = hass.states[this._config.entity];
    if (direct) return direct;
    const id = Object.keys(hass.states).find(
      (e) => e.startsWith("sensor.") && e.endsWith("hyxi_energieplanner_plan")
    );
    return id ? hass.states[id] : undefined;
  }

  set hass(hass) {
    this._hass = hass;
    const state = this._planState();
    const key = state ? state.last_updated : "none";
    if (key !== this._key) {
      this._key = key;
      this._render();
    }
  }

  getCardSize() {
    return 6;
  }

  static getStubConfig() {
    return { entity: "sensor.hyxi_energieplanner_plan" };
  }

  _rows() {
    const state = this._planState();
    const raw = (state && state.attributes.kwartieren) || [];
    const limit = Date.now() + this._config.hours * 3600000;
    return raw
      .map((r) => ({ ...r, t: new Date(r.start).getTime() }))
      .filter((r) => !Number.isNaN(r.t) && r.t < limit);
  }

  _render(resizeOnly = false) {
    if (!this.shadowRoot || !this._hass) return;
    if (resizeOnly && !this._rowsCache) return;
    const rows = resizeOnly ? this._rowsCache : this._rows();
    this._rowsCache = rows;
    const width = Math.max(this.clientWidth || 600, 320);
    const title = this._config.title
      ? `<div class="title">${this._config.title}</div>`
      : "";

    if (!rows.length) {
      this.shadowRoot.innerHTML = `${STYLE}<ha-card>${title}
        <div class="empty">Nog geen plan. Kijk bij de sensor Status waarom.</div></ha-card>`;
      return;
    }

    const pad = { l: 44, r: 12 };
    const innerW = width - 32 - pad.l - pad.r; // ha-card padding
    const t0 = rows[0].t;
    const t1 = rows[rows.length - 1].t + QUARTER_MS;
    const x = (t) => pad.l + ((t - t0) / (t1 - t0)) * innerW;

    // Panelen: [y, hoogte]
    const lane = { y: 4, h: 30 };
    const price = { y: 64, h: 60 };
    const power = { y: 156, h: 76 };
    const soc = { y: 264, h: 48 };
    const axisY = soc.y + soc.h + 16;
    const height = axisY + 6;

    const svg = [];

    // Actiebalk
    for (const b of blocks(rows)) {
      const x0 = x(b.start);
      const w = Math.max(x(b.end) - x0 - 1.5, 1);
      const color = (ACTIONS[b.action] || { color: "#999" }).color;
      svg.push(
        `<rect x="${x0}" y="${lane.y}" width="${w}" height="${lane.h}" rx="5"
          fill="${color}" fill-opacity="${b.action === "eigen_verbruik" ? 0.22 : 0.85}">
          <title>${blockText(b)}${b.kwh >= 0.05 && b.action !== "vasthouden" && b.action !== "eigen_verbruik" ? ` · ${fmt(b.kwh)} kWh` : ""}\n${hhmm(new Date(b.start))}–${hhmm(new Date(b.end))}</title></rect>`
      );
      const text = [blockText(b), ...shortTexts(b)].find((t) => w > t.length * 5.8 + 12);
      if (text) {
        const light = b.action !== "eigen_verbruik";
        svg.push(
          `<text x="${x0 + 6}" y="${lane.y + lane.h / 2 + 4}" class="lane ${light ? "on" : ""}">${text}</text>`
        );
      }
    }

    // Hulplijnen per paneel
    const panel = (p, label, unit) =>
      svg.push(
        `<line x1="${pad.l}" x2="${pad.l + innerW}" y1="${p.y + p.h}" y2="${p.y + p.h}" class="base"/>`,
        `<text x="${pad.l}" y="${p.y - 10}" class="ylab">${label}<tspan class="unit" dx="6">${unit}</tspan></text>`
      );
    const tick = (y, text) =>
      svg.push(`<text x="${pad.l - 8}" y="${y + 3.5}" class="tick" text-anchor="end">${text}</text>`);

    // Prijs (traplijn)
    const prices = rows.map((r) => r.inkoop);
    const rawMin = Math.min(...prices);
    const rawMax = Math.max(...prices);
    const room = Math.max((rawMax - rawMin) * 0.12, 0.005);
    const pMin = rawMin - room;
    const pMax = rawMax + room;
    const py = (v) => price.y + price.h - ((v - pMin) / (pMax - pMin)) * price.h;
    panel(price, "Inkoopprijs", "€/kWh");
    tick(py(rawMax), fmt(rawMax, 2));
    tick(py(rawMin), fmt(rawMin, 2));
    if (pMin < 0 && pMax > 0) {
      svg.push(
        `<line x1="${pad.l}" x2="${pad.l + innerW}" y1="${py(0)}" y2="${py(0)}" class="zero"/>`
      );
    }
    let d = "";
    rows.forEach((r, i) => {
      const xa = x(r.t);
      const xb = x(r.t + QUARTER_MS);
      d += `${i ? "L" : "M"}${xa},${py(r.inkoop)}L${xb},${py(r.inkoop)}`;
    });
    svg.push(`<path d="${d}" fill="none" stroke="${COLORS.price}" stroke-width="1.8"/>`);

    // Zon en verbruik
    const kw = rows.flatMap((r) => [r.zon_w, r.verbruik_w]);
    let wMax = Math.max(...kw, 500) / 1000;
    wMax = Math.ceil(wMax);
    const wy = (w) => power.y + power.h - (w / 1000 / wMax) * power.h;
    panel(power, "Zon en verbruik", "kW");
    tick(wy(wMax * 1000), String(wMax));
    tick(wy(0), "0");
    const mid = (r) => x(r.t + QUARTER_MS / 2);
    let pv = `M${x(t0)},${wy(0)}`;
    rows.forEach((r) => (pv += `L${mid(r)},${wy(r.zon_w)}`));
    pv += `L${x(t1)},${wy(0)}Z`;
    svg.push(
      `<path d="${pv}" fill="${COLORS.pv}" fill-opacity="0.22" stroke="${COLORS.pv}" stroke-width="1.5"/>`
    );
    const load = rows.map((r, i) => `${i ? "L" : "M"}${mid(r)},${wy(r.verbruik_w)}`).join("");
    svg.push(`<path d="${load}" fill="none" stroke="${COLORS.load}" stroke-width="1.5"/>`);

    // Laadtoestand
    const sy = (v) => soc.y + soc.h - (v / 100) * soc.h;
    panel(soc, "Laadtoestand", "%");
    tick(sy(100), "100");
    tick(sy(0), "0");
    svg.push(
      `<line x1="${pad.l}" x2="${pad.l + innerW}" y1="${sy(50)}" y2="${sy(50)}" class="grid"/>`
    );
    let s = `M${x(t0)},${sy(rows[0].soc_start ?? rows[0].soc)}`;
    rows.forEach((r) => (s += `L${x(r.t + QUARTER_MS)},${sy(r.soc)}`));
    svg.push(`<path d="${s}" fill="none" stroke="${COLORS.soc}" stroke-width="2"/>`);

    // Tijdas
    const span = (t1 - t0) / 3600000;
    const step = span > 30 ? 6 : span > 12 ? 3 : 1;
    const first = new Date(t0);
    first.setMinutes(0, 0, 0);
    for (let t = first.getTime() + 3600000; t < t1; t += 3600000) {
      const dt = new Date(t);
      const h = dt.getHours();
      if (h % step) continue;
      const xi = x(t);
      const midnight = h === 0;
      for (const p of [price, power, soc]) {
        svg.push(
          `<line x1="${xi}" x2="${xi}" y1="${p.y}" y2="${p.y + p.h}" class="${midnight ? "day" : "grid"}"/>`
        );
      }
      svg.push(
        `<text x="${xi}" y="${axisY}" class="tick ${midnight ? "strong" : ""}" text-anchor="middle">${
          midnight ? `${DAYS[dt.getDay()]} ${dt.getDate()}` : `${two(h)}:00`
        }</text>`
      );
    }

    // Nu
    const now = Date.now();
    if (now >= t0 && now <= t1) {
      svg.push(
        `<line x1="${x(now)}" x2="${x(now)}" y1="${lane.y}" y2="${soc.y + soc.h}" class="now"/>`
      );
    }

    // Aanwijzer
    svg.push(
      `<line id="cursor" x1="0" x2="0" y1="${lane.y}" y2="${soc.y + soc.h}" class="cursor" visibility="hidden"/>`,
      `<rect id="hit" x="${pad.l}" y="0" width="${innerW}" height="${soc.y + soc.h}" fill="transparent"/>`
    );

    const legend = [
      ["Laden uit net", ACTIONS.laden_uit_net.color],
      ["Ontladen naar net", ACTIONS.ontladen_naar_net.color],
      ["Vasthouden", ACTIONS.vasthouden.color],
      ["Eigen verbruik", ACTIONS.eigen_verbruik.color],
      ["Zon (prognose)", COLORS.pv],
      ["Verbruik (verwacht)", COLORS.load],
    ]
      .map(([n, c]) => `<span><i style="background:${c}"></i>${n}</span>`)
      .join("");

    this.shadowRoot.innerHTML = `${STYLE}<ha-card>${title}
      <div class="wrap">
        <svg width="${width - 32}" height="${height}" viewBox="0 0 ${width - 32} ${height}">${svg.join("")}</svg>
        <div id="tip" class="tip" hidden></div>
      </div>
      <div class="legend">${legend}</div>
    </ha-card>`;

    this._bindHover(rows, x, t0, t1, pad, innerW);
  }

  _bindHover(rows, x, t0, t1, pad, innerW) {
    const root = this.shadowRoot;
    const hit = root.getElementById("hit");
    const cursor = root.getElementById("cursor");
    const tip = root.getElementById("tip");
    const move = (ev) => {
      const rect = hit.getBoundingClientRect();
      const px = ev.clientX - rect.left;
      const t = t0 + (px / rect.width) * (t1 - t0);
      const i = Math.min(rows.length - 1, Math.max(0, Math.floor((t - t0) / QUARTER_MS)));
      const r = rows[i];
      const xi = x(r.t + QUARTER_MS / 2);
      cursor.setAttribute("x1", xi);
      cursor.setAttribute("x2", xi);
      cursor.setAttribute("visibility", "visible");
      const a = ACTIONS[r.actie] || { label: r.actie, color: "#999" };
      const bat =
        Math.abs(r.batterij_w) >= 50
          ? `${r.batterij_w > 0 ? "laadt" : "ontlaadt"} ${fmt(Math.abs(r.batterij_w) / 1000)} kW`
          : "rust";
      tip.innerHTML = `
        <b>${hhmm(new Date(r.t))}–${hhmm(new Date(r.t + QUARTER_MS))}</b>
        <div><i style="background:${a.color}"></i>${a.label} · ${bat}</div>
        <div>Inkoop € ${fmt(r.inkoop, 3)} · terug € ${fmt(r.teruglevering, 3)}</div>
        <div>Zon ${fmt(r.zon_w / 1000)} kW · verbruik ${fmt(r.verbruik_w / 1000)} kW</div>
        <div>Net ${fmt(r.net_w / 1000)} kW · SOC ${fmt(r.soc, 0)}%</div>`;
      tip.hidden = false;
      const left = Math.min(Math.max(xi + 12, 0), pad.l + innerW - 210);
      tip.style.left = `${xi > pad.l + innerW - 220 ? xi - 222 : left}px`;
    };
    const leave = () => {
      cursor.setAttribute("visibility", "hidden");
      tip.hidden = true;
    };
    hit.addEventListener("pointermove", move);
    hit.addEventListener("pointerleave", leave);
  }
}

const STYLE = `<style>
  ha-card { padding: 16px; }
  .title { font-size: 16px; font-weight: 500; margin-bottom: 10px; color: var(--primary-text-color); }
  .wrap { position: relative; }
  svg { display: block; overflow: visible; font-family: inherit; }
  .lane { font-size: 11px; font-weight: 500; fill: var(--primary-text-color); pointer-events: none; }
  .lane.on { fill: #fff; }
  .base { stroke: var(--divider-color, #ddd); stroke-width: 1; }
  .grid { stroke: var(--divider-color, #ddd); stroke-width: 1; stroke-opacity: .45; }
  .day { stroke: var(--secondary-text-color, #888); stroke-width: 1; stroke-opacity: .5; }
  .zero { stroke: var(--secondary-text-color, #888); stroke-dasharray: 2 3; }
  .now { stroke: var(--primary-color, #03a9f4); stroke-width: 1.5; stroke-dasharray: 3 3; }
  .cursor { stroke: var(--primary-text-color); stroke-opacity: .35; }
  .tick, .ylab { font-size: 10px; fill: var(--secondary-text-color, #888); }
  .ylab { font-size: 11px; font-weight: 500; fill: var(--primary-text-color); opacity: .8; }
  .unit { font-weight: 400; fill: var(--secondary-text-color); }
  .tick.strong { font-weight: 600; fill: var(--primary-text-color); }
  .legend { display: flex; flex-wrap: wrap; gap: 14px; margin-top: 10px; padding-left: 44px;
    font-size: 11px; color: var(--secondary-text-color); }
  .legend i, .tip i { display: inline-block; width: 10px; height: 3px; border-radius: 2px;
    margin-right: 6px; vertical-align: middle; }
  .tip { position: absolute; top: 40px; width: 200px; padding: 8px 10px; border-radius: 8px;
    font-size: 11px; line-height: 1.6; pointer-events: none;
    background: var(--card-background-color, #fff); color: var(--primary-text-color);
    box-shadow: 0 2px 10px rgba(0,0,0,.18); border: 1px solid var(--divider-color, #ddd); }
  .tip b { font-weight: 600; }
  .empty { color: var(--secondary-text-color); font-size: 13px; padding: 12px 0; }
</style>`;

if (!customElements.get("hyxi-planner-card")) {
  customElements.define("hyxi-planner-card", HyxiPlannerCard);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: "hyxi-planner-card",
    name: "HYXI Energieplanner",
    description: "Tijdlijn met geplande acties, prijs, zon, verbruik en laadtoestand.",
  });
}
