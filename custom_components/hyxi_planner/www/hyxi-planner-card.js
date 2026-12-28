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
 *   hours: 48                                 # optioneel, hoogstens zoveel uur tonen
 *   costs: true                               # optioneel, kosten en besparing tonen
 *
 * De tijdas begint om 00:00 vandaag en loopt minstens tot het einde van de
 * planhorizon, en verder zolang er prijzen bekend zijn. Een stuk zonder plan
 * wordt grijs gearceerd.
 */

const ACTIONS = {
  laden_uit_net: { label: "Laden", legend: "Laden uit net", color: "#3b82f6" },
  ontladen_naar_net: { label: "Ontladen", legend: "Ontladen naar net", color: "#f97316" },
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
const MONTHS = ["jan", "feb", "mrt", "apr", "mei", "jun", "jul", "aug", "sep", "okt", "nov", "dec"];

// Kosten- en besparingssensoren (vaste ids, zie ids.py).
const COST_SENSORS = [
  ["verwachte_kosten_plan", "Kosten plan"],
  ["kosten_zonder_batterij", "Zonder batterij"],
  ["verwachte_besparing", "Besparing plan"],
  ["bespaard_vandaag", "Bespaard vandaag"],
  ["bespaard_totaal", "Bespaard totaal"],
];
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
      hours: null,
      costs: true,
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

  // Een sensor van de planner op zijn vaste id, of anders een die erop eindigt.
  _sensor(objectId) {
    const hass = this._hass;
    const suffix = `hyxi_energieplanner_${objectId}`;
    const direct = hass.states[`sensor.${suffix}`];
    if (direct) return direct;
    const id = Object.keys(hass.states).find(
      (e) => e.startsWith("sensor.") && e.endsWith(suffix)
    );
    return id ? hass.states[id] : undefined;
  }

  _costValues() {
    if (!this._config.costs) return [];
    return COST_SENSORS.map(([id, label]) => {
      const st = this._sensor(id);
      const v = st ? Number(st.state) : NaN;
      return { label, value: Number.isFinite(v) ? v : null };
    });
  }

  set hass(hass) {
    this._hass = hass;
    const state = this._planState();
    const key = [
      state ? state.last_updated : "none",
      ...this._costValues().map((c) => c.value),
    ].join("|");
    if (key !== this._key) {
      this._key = key;
      this._render();
    }
    this._maybeLoadSocHistory();
  }

  // Gemeten laadtoestand van 00:00 vandaag tot nu, uit de recorder.
  // Hoogstens eens per 5 minuten opgehaald.
  async _maybeLoadSocHistory() {
    const state = this._planState();
    const entity = state && state.attributes.soc_sensor;
    if (!entity || !this._hass.callWS || this._socLoading) return;
    const nowMs = Date.now();
    if (this._socEntity === entity && nowMs - (this._socLoadedAt || 0) < 300000) return;
    this._socLoading = true;
    try {
      const start = new Date(nowMs);
      start.setHours(0, 0, 0, 0);
      const res = await this._hass.callWS({
        type: "history/history_during_period",
        start_time: start.toISOString(),
        end_time: new Date(nowMs).toISOString(),
        entity_ids: [entity],
        minimal_response: true,
        no_attributes: true,
        significant_changes_only: false,
      });
      this._socHistory = ((res && res[entity]) || [])
        .map((p) => ({ t: (p.lu ?? p.lc) * 1000, v: Number(p.s) }))
        .filter((p) => Number.isFinite(p.t) && Number.isFinite(p.v));
      this._socEntity = entity;
      this._socLoadedAt = nowMs;
      this._render();
    } catch (err) {
      // Geen geschiedenis (bijv. geen recorder): dan alleen het plan tonen.
      this._socHistory = [];
      this._socEntity = entity;
      this._socLoadedAt = nowMs;
    } finally {
      this._socLoading = false;
    }
  }

  getCardSize() {
    return 10;
  }

  static getStubConfig() {
    return { entity: "sensor.hyxi_energieplanner_plan" };
  }

  _limit() {
    const h = Number(this._config.hours);
    return h > 0 ? Date.now() + h * 3600000 : Infinity;
  }

  _rows() {
    const state = this._planState();
    const raw = (state && state.attributes.kwartieren) || [];
    this._reason = (state && state.attributes.netladen_uitleg) || null;
    const limit = this._limit();
    return raw
      .map((r) => ({ ...r, t: new Date(r.start).getTime() }))
      .filter((r) => !Number.isNaN(r.t) && r.t < limit);
  }

  // Alle bekende gegevens (ook buiten het plan) en het einde van de horizon.
  _extra() {
    const state = this._planState();
    const attrs = (state && state.attributes) || {};
    const limit = this._limit();
    const timeline = (attrs.tijdlijn || [])
      .map((p) => ({ ...p, t: new Date(p.start).getTime() }))
      .filter((p) => !Number.isNaN(p.t) && p.t < limit);
    const prices = timeline.filter((p) => Number.isFinite(p.inkoop));
    const h = attrs.horizon_einde ? new Date(attrs.horizon_einde).getTime() : NaN;
    return { timeline, prices, horizonEnd: Number.isNaN(h) ? null : Math.min(h, limit) };
  }

  _render(resizeOnly = false) {
    if (!this.shadowRoot || !this._hass) return;
    if (resizeOnly && !this._rowsCache) return;
    const rows = resizeOnly ? this._rowsCache : this._rows();
    const extra = resizeOnly ? this._extraCache : this._extra();
    this._rowsCache = rows;
    this._extraCache = extra;
    const width = Math.max(this.clientWidth || 600, 320);
    const title = this._config.title
      ? `<div class="title">${this._config.title}</div>`
      : "";

    if (!rows.length) {
      this.shadowRoot.innerHTML = `${STYLE}<ha-card>${title}
        <div class="empty">Nog geen plan. Kijk bij de sensor Status waarom.</div></ha-card>`;
      return;
    }

    const pad = { l: 44, r: 44 };
    const innerW = width - 32 - pad.l - pad.r; // ha-card padding
    const planStart = rows[0].t;
    const today = new Date(Date.now());
    today.setHours(0, 0, 0, 0);
    const t0 = Math.min(today.getTime(), planStart);
    const planEnd = rows[rows.length - 1].t + QUARTER_MS;
    // Prijslijn: alle bekende prijzen vanaf het begin van het plan, anders die van het plan.
    const curve = extra.prices.filter((p) => p.t >= t0);
    const priceRows = curve.length ? curve : rows;
    const priceEnd = priceRows[priceRows.length - 1].t + QUARTER_MS;
    // Minstens tot het einde van de horizon, verder zolang er prijzen zijn.
    const t1 = Math.max(planEnd, extra.horizonEnd || 0, priceEnd);
    // Zon en verbruik: de hele tijdlijn, anders alleen het plan.
    const tl = extra.timeline.filter((p) => p.t >= t0 && p.t < t1);
    const pvRows = tl.length ? tl : rows;
    const x = (t) => pad.l + ((t - t0) / (t1 - t0)) * innerW;

    // Panelen: [y, hoogte]
    // Grafiekhoogtes groeien mee met de breedte (tot 1,8 keer).
    const k = Math.min(Math.max(innerW / 640, 1), 1.8);
    const lane = { y: 4, h: 48 };
    const price = { y: lane.y + lane.h + 30, h: Math.round(112 * k) };
    const power = { y: price.y + price.h + 32, h: Math.round(136 * k) };
    const soc = { y: power.y + power.h + 32, h: Math.round(90 * k) };
    const axisY = soc.y + soc.h + 16;
    const height = axisY + 6;

    const svg = [
      `<defs><pattern id="hatch" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
        <rect width="6" height="6" fill="var(--secondary-text-color, #888)" fill-opacity="0.06"/>
        <line x1="0" y1="0" x2="0" y2="6" stroke="var(--secondary-text-color, #888)" stroke-opacity="0.3" stroke-width="1.5"/>
      </pattern></defs>`,
    ];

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

    // Stuk zonder plan: arceren en zeggen waarom.
    const gaps = [];
    if (t0 < planStart) gaps.push([t0, planStart, "Verleden"]);
    const hEnd = extra.horizonEnd || planEnd;
    if (planEnd < Math.min(hEnd, t1)) gaps.push([planEnd, Math.min(hEnd, t1), "Nog geen prijzen"]);
    if (Math.max(planEnd, hEnd) < t1) gaps.push([Math.max(planEnd, hEnd), t1, "Buiten planhorizon"]);
    for (const [ga, gb, label] of gaps) {
      const xa = x(ga);
      const w = x(gb) - xa;
      svg.push(
        `<rect x="${xa}" y="${lane.y}" width="${Math.max(w - 1.5, 1)}" height="${lane.h}" rx="5" fill="url(#hatch)"><title>${label}</title></rect>`
      );
      if (w > label.length * 5.8 + 12) {
        svg.push(`<text x="${xa + 6}" y="${lane.y + lane.h / 2 + 4}" class="lane muted">${label}</text>`);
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
    // Y-as: dunne gestippelde hulplijn met het label links én rechts.
    const yLine = (y, text, dotted = true) => {
      if (dotted) {
        svg.push(
          `<line x1="${pad.l}" x2="${pad.l + innerW}" y1="${y}" y2="${y}" class="hgrid"/>`
        );
      }
      tick(y, text);
      svg.push(
        `<text x="${pad.l + innerW + 8}" y="${y + 3.5}" class="tick" text-anchor="start">${text}</text>`
      );
    };

    // Prijs (traplijn)
    const prices = priceRows.map((r) => r.inkoop);
    const rawMin = Math.min(...prices);
    const rawMax = Math.max(...prices);
    // As in stappen van 10 ct, afgerond naar buiten.
    const P_STEP = 0.1;
    const pMin = Math.floor(rawMin / P_STEP + 1e-9) * P_STEP;
    let pMax = Math.ceil(rawMax / P_STEP - 1e-9) * P_STEP;
    if (pMax - pMin < P_STEP - 1e-9) pMax = pMin + P_STEP;
    const py = (v) => price.y + price.h - ((v - pMin) / (pMax - pMin)) * price.h;
    panel(price, "Inkoopprijs", "€/kWh");
    for (let v = pMin; v <= pMax + 1e-9; v += P_STEP) {
      yLine(py(v), fmt(v, 2), Math.abs(v - pMin) > 1e-9);
    }
    if (pMin < 0 && pMax > 0) {
      svg.push(
        `<line x1="${pad.l}" x2="${pad.l + innerW}" y1="${py(0)}" y2="${py(0)}" class="zero"/>`
      );
    }
    // Bekende prijzen doorgetrokken, voorspelde gestreept.
    const paths = { known: "", est: "" };
    priceRows.forEach((r, i) => {
      const xa = x(r.t);
      const xb = x(r.t + QUARTER_MS);
      const prev = i ? priceRows[i - 1] : null;
      const key = r.voorspeld ? "est" : "known";
      const joined = prev && prev.t + QUARTER_MS === r.t && !!prev.voorspeld === !!r.voorspeld;
      // Bij een wissel tussen bekend en voorspeld: vanaf de vorige prijs verder tekenen.
      const from =
        prev && prev.t + QUARTER_MS === r.t && !joined
          ? `M${xa},${py(prev.inkoop)}L${xa},${py(r.inkoop)}`
          : `M${xa},${py(r.inkoop)}`;
      paths[key] += `${joined ? `L${xa},${py(r.inkoop)}` : from}L${xb},${py(r.inkoop)}`;
    });
    if (paths.known)
      svg.push(`<path d="${paths.known}" fill="none" stroke="${COLORS.price}" stroke-width="1.8"/>`);
    if (paths.est)
      svg.push(
        `<path d="${paths.est}" fill="none" stroke="${COLORS.price}" stroke-width="1.8" stroke-dasharray="4 3"/>`
      );

    // Zon en verbruik
    const kw = pvRows.flatMap((r) => [r.zon_w, r.verbruik_w]);
    // Stapgrootte past zich aan: fijn bij weinig vermogen (winter), 2 kW bij veel (zomer).
    const peakKw = Math.max(...kw, 500) / 1000;
    const W_STEP = peakKw <= 2 ? 0.5 : peakKw <= 4 ? 1 : 2;
    const wMax = Math.max(Math.ceil(peakKw / W_STEP - 1e-9) * W_STEP, W_STEP);
    const wy = (w) => power.y + power.h - (w / 1000 / wMax) * power.h;
    panel(power, "Zon en verbruik", "kW");
    for (let i = 0; i * W_STEP <= wMax + 1e-9; i++) {
      const v = i * W_STEP;
      yLine(wy(v * 1000), W_STEP < 1 ? fmt(v, 1) : String(v), i > 0);
    }
    const mid = (r) => x(r.t + QUARTER_MS / 2);
    const pvStart = pvRows[0].t;
    const pvEnd = pvRows[pvRows.length - 1].t + QUARTER_MS;
    let pv = `M${x(pvStart)},${wy(0)}`;
    pvRows.forEach((r) => (pv += `L${mid(r)},${wy(r.zon_w)}`));
    pv += `L${x(pvEnd)},${wy(0)}Z`;
    svg.push(
      `<path d="${pv}" fill="${COLORS.pv}" fill-opacity="0.22" stroke="${COLORS.pv}" stroke-width="1.5"/>`
    );
    const load = pvRows.map((r, i) => `${i ? "L" : "M"}${mid(r)},${wy(r.verbruik_w)}`).join("");
    svg.push(`<path d="${load}" fill="none" stroke="${COLORS.load}" stroke-width="1.5"/>`);

    // Laadtoestand
    const sy = (v) => soc.y + soc.h - (v / 100) * soc.h;
    panel(soc, "Laadtoestand", "%");
    // As in stappen van 20 %.
    for (let v = 0; v <= 100; v += 20) yLine(sy(v), String(v), v > 0);
    // Gemeten (vandaag tot nu): trap, want de sensor springt per meting.
    const hist = (this._socHistory || []).filter((p) => p.t < Date.now());
    if (hist.length) {
      const nowX = x(Math.min(Date.now(), t1));
      let h = "";
      hist.forEach((p, i) => {
        const xa = x(Math.max(p.t, t0));
        const xb = i + 1 < hist.length ? x(Math.max(hist[i + 1].t, t0)) : nowX;
        h += `${i ? "L" : "M"}${xa},${sy(p.v)}L${xb},${sy(p.v)}`;
      });
      svg.push(`<path d="${h}" fill="none" stroke="${COLORS.soc}" stroke-width="2"/>`);
    }
    // Gepland: gestreept.
    let s = `M${x(planStart)},${sy(rows[0].soc_start ?? rows[0].soc)}`;
    rows.forEach((r) => (s += `L${x(r.t + QUARTER_MS)},${sy(r.soc)}`));
    svg.push(`<path d="${s}" fill="none" stroke="${COLORS.soc}" stroke-width="2" stroke-dasharray="5 3"/>`);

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
      if (midnight) {
        // Dagwissel: doorlopende lijn over de hele hoogte, met de nieuwe datum.
        svg.push(
          `<line x1="${xi}" x2="${xi}" y1="${lane.y - 2}" y2="${soc.y + soc.h}" class="day"/>`,
          `<text x="${Math.min(xi, pad.l + innerW)}" y="${axisY}" class="tick strong" text-anchor="${
            xi > pad.l + innerW - 40 ? "end" : "middle"
          }">${DAYS[dt.getDay()]} ${dt.getDate()} ${MONTHS[dt.getMonth()]}</text>`
        );
        continue;
      }
      for (const p of [price, power, soc]) {
        svg.push(`<line x1="${xi}" x2="${xi}" y1="${p.y}" y2="${p.y + p.h}" class="grid"/>`);
      }
      // Geen uurlabel vlak naast het datumlabel.
      const toMidnight = Math.abs(x(t) - x(new Date(dt).setHours(24, 0, 0, 0)));
      const fromMidnight = Math.abs(x(t) - x(new Date(dt).setHours(0, 0, 0, 0)));
      if (Math.min(toMidnight, fromMidnight) < 60) continue;
      svg.push(
        `<text x="${xi}" y="${axisY}" class="tick" text-anchor="middle">${two(h)}:00</text>`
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

    // Legenda planacties: blokken zoals in de balk, even hoog.
    const actionLegend = [
      ...Object.values(ACTIONS).map(
        (a) => `<span class="chip" style="height:${lane.h}px;background:${a.color};${
          a === ACTIONS.eigen_verbruik ? "opacity:.9;background:" + a.color + "38;" : ""
        }"><b class="${a === ACTIONS.eigen_verbruik ? "" : "on"}">${a.legend || a.label}</b></span>`
      ),
      `<span class="chip hatch" style="height:${lane.h}px"><b>Geen plan</b></span>`,
    ].join("");

    // Legenda grafieklijnen: een stukje van de echte lijn.
    const sample = (inner) =>
      `<svg width="30" height="14" viewBox="0 0 30 14">${inner}</svg>`;
    const lineLegend = [
      ["Inkoopprijs", sample(`<path d="M1,10H10V4H20V8H29" fill="none" stroke="${COLORS.price}" stroke-width="2"/>`)],
      ["Inkoopprijs (voorspeld)", sample(`<path d="M1,10H10V4H20V8H29" fill="none" stroke="${COLORS.price}" stroke-width="2" stroke-dasharray="4 3"/>`)],
      ["Zon (prognose)", sample(`<path d="M1,13L8,5L15,2L22,5L29,13Z" fill="${COLORS.pv}" fill-opacity="0.22" stroke="${COLORS.pv}" stroke-width="1.5"/>`)],
      ["Verbruik (verwacht)", sample(`<path d="M1,8L8,6L15,9L22,7L29,8" fill="none" stroke="${COLORS.load}" stroke-width="1.8"/>`)],
      ["Laadtoestand (gemeten)", sample(`<path d="M1,11H10V6H20V8H29" fill="none" stroke="${COLORS.soc}" stroke-width="2"/>`)],
      ["Laadtoestand (gepland)", sample(`<path d="M1,12L12,3L29,6" fill="none" stroke="${COLORS.soc}" stroke-width="2" stroke-dasharray="5 3"/>`)],
      ["Nu", sample(`<line x1="15" x2="15" y1="0" y2="14" class="now"/>`)],
      ["Dagwissel 00:00", sample(`<line x1="15" x2="15" y1="0" y2="14" class="day"/>`)],
    ]
      .map(([n, svg]) => `<span>${svg}${n}</span>`)
      .join("");

    const costs = this._costValues();
    const costHtml = costs.length
      ? `<div class="costs">${costs
          .map(
            (c) => `<div><span>${c.label}</span><b>${
              c.value === null ? "–" : `€ ${fmt(c.value, 2)}`
            }</b></div>`
          )
          .join("")}</div>`
      : "";

    this.shadowRoot.innerHTML = `${STYLE}<ha-card>${title}
      <div class="actions">${actionLegend}</div>
      <div class="wrap">
        <svg width="${width - 32}" height="${height}" viewBox="0 0 ${width - 32} ${height}">${svg.join("")}</svg>
        <div id="tip" class="tip" hidden></div>
      </div>
      <div class="legend">${lineLegend}</div>
      ${costHtml}
    </ha-card>`;

    this._bindHover(rows, tl, planStart, planEnd, x, t0, t1, pad, innerW);
  }

  _bindHover(rows, timeline, planStart, planEnd, x, t0, t1, pad, innerW) {
    const root = this.shadowRoot;
    const hit = root.getElementById("hit");
    const cursor = root.getElementById("cursor");
    const tip = root.getElementById("tip");
    const move = (ev) => {
      const rect = hit.getBoundingClientRect();
      const px = ev.clientX - rect.left;
      const t = t0 + (px / rect.width) * (t1 - t0);
      const place = (xi) => {
        tip.hidden = false;
        const w = tip.classList.contains("wide") ? 290 : 220;
        const left = Math.min(Math.max(xi + 12, 0), pad.l + innerW - w + 10);
        tip.style.left = `${xi > pad.l + innerW - w ? Math.max(xi - w - 2, 0) : left}px`;
      };
      const measured = (until) => {
        const hist = (this._socHistory || []).filter((q) => q.t <= until);
        return hist.length && until <= Date.now() + QUARTER_MS
          ? `<div>SOC gemeten ${fmt(hist[hist.length - 1].v, 0)}%</div>`
          : "";
      };
      if (t < planStart || t >= planEnd) {
        // Buiten het plan: alleen de prijs, als die bekend is.
        const slot = planStart + Math.floor((t - planStart) / QUARTER_MS) * QUARTER_MS;
        const p = timeline.find((q) => q.t === slot);
        const xi = x(slot + QUARTER_MS / 2);
        cursor.setAttribute("x1", xi);
        cursor.setAttribute("x2", xi);
        cursor.setAttribute("visibility", "visible");
        tip.classList.remove("wide");
        tip.innerHTML = `
          <b>${hhmm(new Date(slot))}–${hhmm(new Date(slot + QUARTER_MS))}</b>
          <div>Geen plan</div>
          ${p && Number.isFinite(p.inkoop) ? `<div>Inkoop € ${fmt(p.inkoop, 3)}${p.voorspeld ? " (voorspeld)" : ""}</div>` : "<div>Prijs nog niet bekend</div>"}
          ${p ? `<div>Zon ${fmt(p.zon_w / 1000)} kW · verbruik ${fmt(p.verbruik_w / 1000)} kW</div>` : ""}
          ${measured(slot + QUARTER_MS)}`;
        place(xi);
        return;
      }
      const i = Math.min(rows.length - 1, Math.max(0, Math.floor((t - planStart) / QUARTER_MS)));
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
        <div>Inkoop € ${fmt(r.inkoop, 3)} · terug € ${fmt(r.teruglevering, 3)}${r.voorspeld ? " (voorspeld)" : ""}</div>
        <div>Zon ${fmt(r.zon_w / 1000)} kW · verbruik ${fmt(r.verbruik_w / 1000)} kW</div>
        <div>Net ${fmt(r.net_w / 1000)} kW · SOC ${fmt(r.soc, 0)}%</div>
        ${r.actie === "laden_uit_net" ? reasonHtml(this._reason) : ""}`;
      tip.classList.toggle("wide", r.actie === "laden_uit_net" && !!this._reason);
      place(xi);
    };
    const leave = () => {
      cursor.setAttribute("visibility", "hidden");
      tip.hidden = true;
    };
    hit.addEventListener("pointermove", move);
    hit.addEventListener("pointerleave", leave);
  }
}

/** Uitleg in de pop-up: waarom het plan uit het net laadt. */
function reasonHtml(r) {
  if (!r) return "";
  const m = r.met_netladen || {};
  const z = r.zonder_netladen || {};
  const eur = (v) => (Number.isFinite(v) ? `€ ${fmt(v, 2)}` : "–");
  const row = (label, a, b) => `<tr><td>${label}</td><td>${a}</td><td>${b}</td></tr>`;
  return `<div class="why">
    <b>Waarom laden uit net?</b> <span style="opacity:.7">(plan van ${r.bepaald_om})</span>
    <div>In totaal ${fmt(r.netladen_kwh)} kWh uit het net.</div>
    <div>Voordeel binnen plan ${eur(r.voordeel_binnen_plan_eur)}</div>
    <div>Restwaarde ${eur(r.voordeel_restwaarde_eur)} (${fmt(r.extra_restlading_kwh)} kWh meer over om ${r.plan_einde}, à € ${fmt(r.restwaarde_per_kwh, 3)})</div>
    <table>
      ${row("", "<b>met</b>", "<b>zonder</b>")}
      ${row("Kosten plan", eur(m.kosten), eur(z.kosten))}
      ${row("Batterij → net", `${fmt(m.ontladen_naar_net_kwh)} kWh`, `${fmt(z.ontladen_naar_net_kwh)} kWh`)}
      ${row("Zon → net", `${fmt(m.zon_teruggeleverd_kwh)} kWh`, `${fmt(z.zon_teruggeleverd_kwh)} kWh`)}
      ${row("SOC einde plan", `${fmt(m.soc_einde_plan, 0)}%`, `${fmt(z.soc_einde_plan, 0)}%`)}
    </table>
    <div style="opacity:.7">Zon verwacht ${fmt(r.zon_verwacht_kwh)} kWh, verbruik ${fmt(r.verbruik_verwacht_kwh)} kWh tot ${r.plan_einde}</div>
  </div>`;
}

const STYLE = `<style>
  :host { display: block; }
  ha-card { padding: 16px; }
  .title { font-size: 16px; font-weight: 500; margin-bottom: 10px; color: var(--primary-text-color); }
  .wrap { position: relative; }
  svg { display: block; overflow: visible; font-family: inherit; }
  .lane { font-size: 12px; font-weight: 500; fill: var(--primary-text-color); pointer-events: none; }
  .lane.on { fill: #fff; }
  .base { stroke: var(--divider-color, #ddd); stroke-width: 1; }
  .grid { stroke: var(--divider-color, #ddd); stroke-width: 1; stroke-opacity: .45; }
  .day { stroke: var(--primary-text-color); stroke-width: 1.5; stroke-opacity: .55; }
  .lane.muted { fill: var(--secondary-text-color, #888); font-weight: 400; }
  .costs { display: grid; grid-template-columns: repeat(auto-fit, minmax(110px, 1fr)); gap: 8px;
    margin-top: 14px; padding-top: 12px; border-top: 1px solid var(--divider-color, #ddd); }
  .costs div { display: flex; flex-direction: column; gap: 2px; }
  .costs span { font-size: 11px; color: var(--secondary-text-color, #888); }
  .costs b { font-size: 15px; font-weight: 500; color: var(--primary-text-color); }
  .hgrid { stroke: var(--secondary-text-color, #888); stroke-width: 1; stroke-opacity: .35;
    stroke-dasharray: 2 4; }
  .zero { stroke: var(--secondary-text-color, #888); stroke-dasharray: 2 3; }
  .now { stroke: var(--primary-color, #03a9f4); stroke-width: 1.5; stroke-dasharray: 3 3; }
  .cursor { stroke: var(--primary-text-color); stroke-opacity: .35; }
  .tick, .ylab { font-size: 12px; fill: var(--secondary-text-color, #888); }
  .ylab { font-size: 13px; font-weight: 500; fill: var(--primary-text-color); opacity: .8; }
  .unit { font-weight: 400; fill: var(--secondary-text-color); }
  .tick.strong { font-weight: 600; fill: var(--primary-text-color); }
  .actions { display: flex; flex-wrap: wrap; gap: 6px; margin: 0 0 12px 44px; }
  .chip { display: inline-flex; align-items: center; padding: 0 12px; border-radius: 5px;
    box-sizing: border-box; font-size: 12px; }
  .chip b { font-weight: 500; color: var(--primary-text-color); }
  .chip b.on { color: #fff; }
  .chip.hatch { background: repeating-linear-gradient(45deg, rgba(136,136,136,.3) 0 1.5px,
    rgba(136,136,136,.06) 1.5px 6px); }
  .chip.hatch b { color: var(--secondary-text-color, #888); font-weight: 400; }
  .legend span { display: inline-flex; align-items: center; gap: 6px; }
  .legend svg { overflow: visible; }
  .legend { display: flex; flex-wrap: wrap; gap: 14px; margin-top: 10px; padding-left: 44px;
    font-size: 11px; color: var(--secondary-text-color); }
  .legend i, .tip i { display: inline-block; width: 10px; height: 3px; border-radius: 2px;
    margin-right: 6px; vertical-align: middle; }
  .tip { position: absolute; top: 40px; width: 200px; padding: 8px 10px; border-radius: 8px;
    font-size: 11px; line-height: 1.6; pointer-events: none;
    background: var(--card-background-color, #fff); color: var(--primary-text-color);
    box-shadow: 0 2px 10px rgba(0,0,0,.18); border: 1px solid var(--divider-color, #ddd); }
  .tip b { font-weight: 600; }
  .tip.wide { width: 270px; }
  .tip .why { margin-top: 6px; padding-top: 6px; border-top: 1px solid var(--divider-color, #ddd); }
  .tip .why table { border-collapse: collapse; width: 100%; }
  .tip .why td { padding: 0 4px 0 0; white-space: nowrap; }
  .tip .why td + td { text-align: right; }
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
