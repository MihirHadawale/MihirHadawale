// Full-universe Screener scrape, run in the Claude desktop browser on a screener.in tab
// (container proxy blocks screener.in). Paste into the console / javascript tool:
//   await scrapeAll(SYMBOLS, {workers: 2})   then   copy(JSON.stringify(window.__SCRAPE))
// Save the JSON to /mnt/project-files/trading-data/raw/screener-<date>.json and run screen.py.
// Rules enforced: consolidated page first; falls back to standalone ONLY when consolidated has
// no price, and re-fetches every std fallback on consolidated at the end (rate-limit 429s cause
// false fallbacks). Results persist in localStorage key 'SCRAPE_<date>' so a crash resumes.
// NOTE: written from the parser used 24 Nov-3 Dec; not re-run against live pages from the repo.
const num = t => { if (t == null) return null; const v = parseFloat(String(t).replace(/[₹,%\s]/g, '').replace(/Cr\.?/, '')); return isNaN(v) ? null : v; };
function rowVals(doc, sec, label) {
  const tbl = doc.querySelector(`#${sec} table`); if (!tbl) return null;
  for (const tr of tbl.querySelectorAll('tbody tr')) {
    const c = tr.querySelectorAll('td'); if (!c.length) continue;
    if (c[0].textContent.trim().replace(/\s*\+$/, '').toLowerCase().startsWith(label.toLowerCase()))
      return [...c].slice(1).map(td => num(td.textContent));
  }
  return null;
}
function ratio(doc, name) {
  for (const li of doc.querySelectorAll('#top-ratios li')) {
    if (li.querySelector('.name')?.textContent.trim().toLowerCase().startsWith(name.toLowerCase()))
      return [...li.querySelectorAll('.number')].map(n => num(n.textContent));
  }
  return [];
}
const sum4 = a => a && a.length >= 4 ? a.slice(-4).reduce((x, y) => x + (y || 0), 0) : null;
const prev4 = a => a && a.length >= 8 ? a.slice(-8, -4).reduce((x, y) => x + (y || 0), 0) : null;
function parse(html, sym, basis) {
  const doc = new DOMParser().parseFromString(html, 'text/html');
  const price = ratio(doc, 'Current Price')[0] ?? null;
  const hl = ratio(doc, 'High / Low');
  const sales = rowVals(doc, 'quarters', 'Sales') || rowVals(doc, 'quarters', 'Revenue');
  const pat = rowVals(doc, 'quarters', 'Net Profit');
  const borr = rowVals(doc, 'balance-sheet', 'Borrowings');
  const res = rowVals(doc, 'balance-sheet', 'Reserves');
  const shp = id => { const v = rowVals(doc, 'quarterly-shp', id) || rowVals(doc, 'shareholding', id); return v ? v[v.length - 1] : null; };
  const fii = shp('FIIs'), dii = shp('DIIs');
  return { symbol: sym, basis, price, high52: hl[0] ?? null, low52: hl[1] ?? null, mcap: ratio(doc, 'Market Cap')[0] ?? null,
    sector: doc.querySelector('a[href*="/market/"]')?.textContent.trim() || '',
    sales_ttm: sum4(sales), sales_ttm_prev: prev4(sales), pat_ttm: sum4(pat), pat_ttm_prev: prev4(pat),
    borrowings: borr ? borr[borr.length - 1] : null, reserves: res ? res[res.length - 1] : null, is_lender: !borr,
    promoter: shp('Promoters') ?? (shp('Public') != null ? 0 : null), public: shp('Public'), fii_dii: (fii || 0) + (dii || 0), pledge: null,
    avg_traded_lakh: null /* filled from NSE bhavcopy get_volume_analysis: avg(close*volume)/1e5 */ };
}
async function fetchOne(sym, std) {
  const url = `/company/${encodeURIComponent(sym)}/${std ? '' : 'consolidated/'}`;
  for (let i = 0; i < 5; i++) {
    const r = await fetch(url); if (r.status === 429) { await new Promise(z => setTimeout(z, 2000 * (i + 1))); continue; }
    if (!r.ok) return null; return parse(await r.text(), sym, std ? 'standalone' : 'consolidated');
  }
  return null;
}
async function scrapeAll(symbols, { workers = 2 } = {}) {
  const key = 'SCRAPE_' + new Date().toISOString().slice(0, 10);
  const R = JSON.parse(localStorage.getItem(key) || '{}'); const q = symbols.filter(s => !R[s]);
  async function w() { while (q.length) { const s = q.shift(); let d = await fetchOne(s, false); const thin = x => !x || x.price == null || x.sales_ttm_prev == null || x.pat_ttm_prev == null;
      if (thin(d)) { const e = await fetchOne(s, true); if (e && (!thin(e) || !d || d.price == null)) d = e; } /* consolidated page can exist with < 8 quarters */
      R[s] = d || { symbol: s, error: true }; localStorage.setItem(key, JSON.stringify(R)); } }
  await Promise.all(Array.from({ length: workers }, w));
  for (const s of Object.keys(R)) if (R[s].basis === 'standalone') { const c = await fetchOne(s, false); if (c && c.price != null) R[s] = c; }
  localStorage.setItem(key, JSON.stringify(R));
  window.__SCRAPE = { _meta: { scraped_at: new Date().toISOString(), price_basis: 'Screener current price at scrape time', n: Object.keys(R).length }, stocks: Object.values(R).filter(x => !x.error) };
  return window.__SCRAPE._meta;
}
