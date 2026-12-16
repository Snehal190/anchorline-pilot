/* Shared helpers for the three dashboard views. All content from data is escaped. */
window.AL = (function () {
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const money = (x, d = 2) => x == null || isNaN(x) ? "—" : (x < 0 ? "-$" : "$") + Math.abs(x).toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });
  const pct = (x, d = 2) => x == null || isNaN(x) ? "—" : (x >= 0 ? "+" : "") + x.toFixed(d) + "%";
  const dir = (x) => x == null ? "" : x >= 0 ? "pos up" : "neg down";
  const date = (s) => s ? new Date(s).toLocaleString("en-IN", { timeZone: "Asia/Kolkata", day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" }) + " IST" : "—";
  const day = (s) => s ? new Date(s + (s.length === 10 ? "T12:00:00Z" : "")).toLocaleDateString("en-GB", { day: "2-digit", month: "short" }) : "—";
  const safeUrl = (u) => /^https?:\/\//i.test(u || "") ? u : null;

  async function load() {
    const r = await fetch("data/dashboard.json?t=" + Date.now(), { cache: "no-store" });
    if (!r.ok) throw new Error("dashboard data not found");
    return r.json();
  }

  const LOGO = '<svg viewBox="0 0 26.9 16.6" fill="none" aria-hidden="true"><ellipse cx="13.25" cy="8.4" rx="13.2" ry="2.9" transform="rotate(-25 13.25 8.4)" stroke="currentColor" stroke-width="1.25"/><circle cx="13.25" cy="8.4" r="8.8" fill="#080808"/><circle cx="13.25" cy="8.4" r="8.1" fill="currentColor"/><ellipse cx="13.25" cy="8.4" rx="13.2" ry="2.9" transform="rotate(-25 13.25 8.4)" stroke="#080808" stroke-width="0.9" stroke-dasharray="28.2 28.2"/><ellipse cx="13.25" cy="8.4" rx="13.2" ry="2.9" transform="rotate(-25 13.25 8.4)" stroke="currentColor" stroke-width="1.25" stroke-dasharray="28.2 28.2"/></svg>';

  function nav(current) {
    const links = [["owner.html", "Owner"], ["karthik.html", "Investment head"], ["family.html", "Family"]];
    return `<nav class="nav" aria-label="Primary"><a class="brand" href="index.html">${LOGO}Anchorline</a>
      <div class="tabs">${links.map(([h, l]) => `<a href="${h}"${h === current ? ' aria-current="page"' : ""}>${l}</a>`).join("")}</div></nav>`;
  }

  function footer(d) {
    return `<footer><span>Paper trading only · no real money · Alpaca paper account</span>
      <span>Data updated ${esc(date(d.generated_at))} · refreshes every run (about every 30 min in US hours)</span></footer>`;
  }

  /* Series for the value chart: Alpaca portfolio history, else our own snapshots. */
  function equitySeries(d) {
    let pts = (d.equity_history || []).map((p) => ({ t: p.t * 1000, v: p.equity }));
    const start = new Date(d.pilot.pilot_start + "T00:00:00-05:00").getTime();
    pts = pts.filter((p) => p.t >= start - 86400000);
    if (pts.length < 2) pts = (d.snapshots || []).map((s) => ({ t: new Date(s.t).getTime(), v: s.equity }));
    const spy = (d.snapshots || []).filter((s) => s.spy).map((s) => ({ t: new Date(s.t).getTime(), v: s.spy }));
    return { pts, spy };
  }

  /* Portfolio vs S&P 500, both indexed to 100 at the first point: one axis, two lines. */
  function lineChart(el, d, scale = 1, label = "Portfolio") {
    const { pts, spy } = equitySeries(d);
    if (pts.length < 2) { el.innerHTML = '<div class="empty">The chart appears after the first trading runs.</div>'; return; }
    const base = d.pilot.starting_capital;
    const P = pts.map((p) => ({ t: p.t, v: p.v / base * 100, raw: p.v * scale }));
    const S = spy.length > 1 ? spy.map((p) => ({ t: p.t, v: p.v / spy[0].v * 100 })) : [];
    const W = 960, H = 300, L = 48, R = 86, T = 14, B = 30;
    const all = P.concat(S);
    const t0 = Math.min(...all.map((p) => p.t)), t1 = Math.max(...all.map((p) => p.t));
    let lo = Math.min(...all.map((p) => p.v), 100), hi = Math.max(...all.map((p) => p.v), 100);
    const pad = Math.max(0.25, (hi - lo) * 0.15); lo -= pad; hi += pad;
    const x = (t) => L + (t - t0) / Math.max(1, t1 - t0) * (W - L - R);
    const y = (v) => T + (hi - v) / (hi - lo) * (H - T - B);
    const path = (arr) => arr.map((p, i) => (i ? "L" : "M") + x(p.t).toFixed(1) + " " + y(p.v).toFixed(1)).join("");
    const ticks = 4, grid = [];
    for (let i = 0; i <= ticks; i++) {
      const v = lo + (hi - lo) * i / ticks;
      grid.push(`<line x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}" stroke="rgba(255,255,255,.06)"/>
        <text x="${L - 8}" y="${y(v) + 4}" text-anchor="end" fill="#64748B" font-family="Geist Mono,monospace" font-size="10">${v.toFixed(1)}</text>`);
    }
    const days = [...new Set(all.map((p) => new Date(p.t).toISOString().slice(0, 10)))];
    const xl = days.map((dd) => { const t = new Date(dd + "T15:00:00Z").getTime(); return t >= t0 && t <= t1 ? `<text x="${x(t)}" y="${H - 8}" text-anchor="middle" fill="#64748B" font-family="Geist Mono,monospace" font-size="10">${day(dd)}</text>` : ""; }).join("");
    const lastP = P[P.length - 1], lastS = S[S.length - 1];
    let lp = y(lastP.v), ls = lastS ? y(lastS.v) : null;
    if (ls != null && Math.abs(lp - ls) < 14) { if (lp < ls) { lp -= 7; ls += 7; } else { lp += 7; ls -= 7; } }
    el.innerHTML = `<div class="chart"><svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(label)} value indexed to 100 versus the S&P 500">
      ${grid.join("")}<line x1="${L}" x2="${W - R}" y1="${y(100)}" y2="${y(100)}" stroke="rgba(255,255,255,.22)" stroke-dasharray="2 4"/>
      ${xl}
      ${S.length ? `<path d="${path(S)}" fill="none" stroke="#8B5CF6" stroke-width="2" stroke-dasharray="5 5" stroke-linejoin="round"/>` : ""}
      <path d="${path(P)}" fill="none" stroke="#10B981" stroke-width="2" stroke-linejoin="round"/>
      <circle cx="${x(lastP.t)}" cy="${y(lastP.v)}" r="4" fill="#10B981" stroke="#080808" stroke-width="2"/>
      <text x="${x(lastP.t) + 10}" y="${lp + 4}" fill="#E2E8F0" font-family="Geist Mono,monospace" font-size="11">${esc(label)} ${(lastP.v - 100 >= 0 ? "+" : "") + (lastP.v - 100).toFixed(2)}%</text>
      ${lastS ? `<text x="${x(lastS.t) + 10}" y="${ls + 4}" fill="#94A3B8" font-family="Geist Mono,monospace" font-size="11">S&amp;P ${(lastS.v - 100 >= 0 ? "+" : "") + (lastS.v - 100).toFixed(2)}%</text>` : ""}
      <line class="xh" x1="0" x2="0" y1="${T}" y2="${H - B}" stroke="rgba(255,255,255,.25)" visibility="hidden"/>
      <circle class="xd" r="5" fill="#10B981" stroke="#080808" stroke-width="2" visibility="hidden"/>
      <rect x="${L}" y="${T}" width="${W - L - R}" height="${H - T - B}" fill="transparent" class="hit"/>
    </svg><div class="tip"></div></div>
    <div class="legend"><span><i></i>${esc(label)}</span>${S.length ? '<span><i class="dash"></i>S&amp;P 500 (SPY)</span>' : ""}<span>Indexed: start = 100</span></div>`;
    const svg = el.querySelector("svg"), tip = el.querySelector(".tip"), xh = el.querySelector(".xh"), xd = el.querySelector(".xd");
    el.querySelector(".hit").addEventListener("mousemove", (e) => {
      const r = svg.getBoundingClientRect(); const mx = (e.clientX - r.left) / r.width * W;
      let best = P[0]; for (const p of P) if (Math.abs(x(p.t) - mx) < Math.abs(x(best.t) - mx)) best = p;
      let sb = null; for (const p of S) if (!sb || Math.abs(p.t - best.t) < Math.abs(sb.t - best.t)) sb = p;
      xh.setAttribute("x1", x(best.t)); xh.setAttribute("x2", x(best.t)); xh.setAttribute("visibility", "visible");
      xd.setAttribute("cx", x(best.t)); xd.setAttribute("cy", y(best.v)); xd.setAttribute("visibility", "visible");
      tip.innerHTML = `${esc(date(new Date(best.t).toISOString()))}<br>${esc(label)}: ${money(best.raw)} (${pct(best.v - 100)})` + (sb ? `<br>S&amp;P 500: ${pct(sb.v - 100)}` : "");
      tip.style.opacity = 1;
      const px = x(best.t) / W * r.width; tip.style.left = Math.min(px + 30, r.width - 210) + "px"; tip.style.top = (y(best.v) / H * r.height) + "px";
    });
    el.querySelector(".hit").addEventListener("mouseleave", () => { tip.style.opacity = 0; xh.setAttribute("visibility", "hidden"); xd.setAttribute("visibility", "hidden"); });
  }

  function eventLink(ev) {
    if (!ev) return "";
    const u = safeUrl(ev.url);
    const h = esc(ev.headline || "");
    return `<small>${u ? `<a href="${esc(u)}" target="_blank" rel="noopener noreferrer">${h}</a>` : h} — ${esc(ev.source_name || "")}, ${esc(date(ev.published_at))}</small>`;
  }

  /* Moving bar at the top: market, holdings, then the latest headlines with the system's verdict. */
  function marquee(d) {
    const items = [];
    (d.ticker || []).forEach((t) => items.push(`<span class="marquee-item"><b>${esc(t.symbol)}</b>${money(t.price)}<span class="${dir(t.change_pct)}">${pct(t.change_pct)}</span>${t.held ? '<span class="tag on">held</span>' : ""}</span>`));
    (d.news_feed || []).slice(0, 18).forEach((n) => {
      const u = safeUrl(n.url);
      items.push(`<a class="marquee-item" ${u ? `href="${esc(u)}" target="_blank" rel="noopener noreferrer"` : ""}><b>${esc(n.symbol)}</b>${esc(n.headline.slice(0, 90))}${n.headline.length > 90 ? "…" : ""}<span class="tag ${n.verdict === "buy" ? "buy" : n.verdict === "avoid" ? "avoid" : ""}">${esc(n.verdict)}</span></a>`);
    });
    if (!items.length) items.push('<span class="marquee-item">Waiting for the first run of the day…</span>');
    const row = items.join("");
    const dur = Math.max(40, items.length * 6);
    return `<div class="marquee" role="region" aria-label="Live market and news ticker"><div class="marquee-track" style="--dur:${dur}s">${row}<span aria-hidden="true" style="display:contents">${row}</span></div></div>`;
  }

  /* Flashcards: one card per headline the system read, with its verdict and reasoning. */
  function flashcards(el, d, limit = 24) {
    const feed = (d.news_feed || []).slice(0, limit);
    if (!feed.length) { el.innerHTML = '<div class="empty">News cards appear after the next run.</div>'; return; }
    const groups = { all: "All", buy: "Bought", avoid: "Avoided", "not shortlisted": "Not shortlisted" };
    const render = (f) => feed.filter((n) => f === "all" || n.verdict === f).map((n) => {
      const u = safeUrl(n.url);
      return `<article class="flash"><div class="top"><span class="sym">${esc(n.symbol)}</span><span class="tag ${n.verdict === "buy" ? "buy" : n.verdict === "avoid" || n.verdict === "sell_if_held" ? "avoid" : ""}">${esc(n.verdict)}${n.score != null ? " · " + n.score.toFixed(2) : ""}</span></div>
        <h4>${u ? `<a href="${esc(u)}" target="_blank" rel="noopener noreferrer">${esc(n.headline)}</a>` : esc(n.headline)}</h4>
        ${n.note ? `<p>${esc(n.note)}</p>` : ""}
        <div class="foot"><span>${esc(n.source)}</span><span>${esc(date(n.t))}</span></div></article>`;
    }).join("") || '<div class="empty">None in this group.</div>';
    el.innerHTML = `<div class="filters" role="group" aria-label="Filter news">${Object.entries(groups).map(([k, v], i) => `<button type="button" data-f="${esc(k)}" aria-pressed="${i === 0}">${v}</button>`).join("")}</div>
      <div class="cards" style="margin-top:18px">${render("all")}</div>`;
    el.querySelectorAll(".filters button").forEach((b) => b.addEventListener("click", () => {
      el.querySelectorAll(".filters button").forEach((x) => x.setAttribute("aria-pressed", x === b));
      el.querySelector(".cards").innerHTML = render(b.dataset.f);
    }));
  }

  function quote(d) {
    const q = d.quote;
    if (!q) return "";
    return `<figure class="quote rise d1"><span class="mark" aria-hidden="true">&ldquo;</span><div><blockquote>${esc(q.text)}</blockquote><cite>— ${esc(q.by)} · quote of the day</cite></div></figure>`;
  }

  return { esc, money, pct, dir, date, day, load, nav, footer, lineChart, eventLink, safeUrl, marquee, flashcards, quote };
})();
