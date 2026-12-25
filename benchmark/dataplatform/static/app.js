{
const $ = id => document.getElementById(id);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmtN = n => Number(n || 0).toLocaleString('vi-VN');
const fmtBytes = b => b < 1024 ? `${b} B` : b < 1048576 ? `${(b / 1024).toFixed(0)} KB` : `${(b / 1048576).toFixed(1)} MB`;
const DB_FILE = 'dataplatform.sqlite';

async function api(path, body) {
  const opt = body !== undefined ? {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)} : {};
  const r = await fetch('/api' + path, opt);
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof data.detail === 'string' ? data.detail : data.detail ? JSON.stringify(data.detail) : r.statusText);
  return data;
}

// ================================================================ Source
const src = {mode: 'upload', upload: null, ok: false};
const dst = {ok: false};
let busyUpload = false, poll = null;

function setMode(m) {
  src.mode = m;
  document.querySelectorAll('.seg button').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.mode === m)));
  $('mode-upload').hidden = m !== 'upload';
  $('mode-link').hidden = m !== 'link';
  setSrc(false, '');
  if (m === 'upload' && src.upload) verifySource(true);
  if (m === 'link' && $('src-url').value.trim()) verifySource(true);
}
function srcValue() { return src.mode === 'upload' ? (src.upload ? 'upload:' + src.upload : '') : $('src-url').value.trim(); }
function setSrc(ok, text, bad) {
  src.ok = ok;
  $('src-state').textContent = text;
  $('src-state').className = 'state' + (ok ? ' ok' : bad ? ' bad' : '');
  gate();
}
function setDst(ok, text, bad) {
  dst.ok = ok;
  $('dst-state').textContent = text;
  $('dst-state').className = 'state' + (ok ? ' ok' : bad ? ' bad' : '');
  gate();
}
function gate() { $('proceed').disabled = !(src.ok && dst.ok) || busyUpload || !!poll; }

async function verifySource(quiet) {
  const v = srcValue();
  if (!v) return setSrc(false, '');
  if (!quiet) setSrc(false, 'Đang kiểm tra…');
  try {
    const r = await api('/source/verify', {url: v});
    if (r.ok) {
      const fm = Object.entries(r.formats).slice(0, 5).map(([k, n]) => `${n} ${k.replace('.', '')}`).join(' · ');
      setSrc(true, `✓ ${r.message}${fm ? ' (' + fm + ')' : ''}`);
    } else setSrc(false, '✗ ' + r.message, true);
  } catch (e) {
    if (src.mode === 'upload') { src.upload = null; $('up').hidden = true; $('drop').hidden = false; }
    setSrc(false, '✗ ' + e.message, true);
  }
}

// ---- upload a folder
const SKIP = /(^|\/)(\.[^/]*|thumbs\.db|desktop\.ini|~\$[^/]*)$/i;

async function entriesOf(entry, prefix, out) {
  if (entry.isFile) {
    const file = await new Promise((res, rej) => entry.file(res, rej));
    out.push({file, rel: prefix + entry.name});
  } else if (entry.isDirectory) {
    const reader = entry.createReader();
    let batch;
    do {
      batch = await new Promise((res, rej) => reader.readEntries(res, rej));
      for (const e of batch) await entriesOf(e, prefix + entry.name + '/', out);
    } while (batch.length);
  }
}

function stripTop(items) {
  const tops = new Set(items.map(i => i.rel.split('/')[0]));
  if (tops.size === 1 && items.every(i => i.rel.includes('/'))) {
    const top = [...tops][0];
    return {name: top, items: items.map(i => ({...i, rel: i.rel.slice(top.length + 1)}))};
  }
  return {name: items.length === 1 ? items[0].rel : `${items.length} mục`, items};
}

async function uploadFolder(list) {
  list = list.filter(i => !SKIP.test(i.rel));
  if (!list.length) return setSrc(false, '✗ Thư mục trống', true);
  const {name, items} = stripTop(list);
  busyUpload = true;
  src.upload = null;
  $('drop').hidden = true; $('up').hidden = false;
  $('up-name').textContent = name; $('up-count').textContent = '';
  $('up-again').hidden = true;
  const bar = $('up-bar'), total = items.reduce((s, i) => s + i.file.size, 0) || 1;
  bar.className = 'obar thin running';
  let sent = 0, done = 0;
  const failed = [];
  const show = () => {
    bar.firstElementChild.style.width = `${Math.min(100, 100 * sent / total)}%`;
    setSrc(false, `Đang tải lên ${done}/${items.length} file · ${fmtBytes(sent)} / ${fmtBytes(total)}`);
  };
  try {
    const {id} = await api('/uploads', {});
    const queue = items.slice();
    const worker = async () => {
      for (let it; (it = queue.shift());) {
        try {
          const r = await fetch(`/api/uploads/${id}/file?path=${encodeURIComponent(it.rel)}`, {method: 'PUT', body: it.file});
          if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
        } catch (e) { failed.push(`${it.rel}: ${e.message}`); }
        sent += it.file.size; done++; show();
      }
    };
    show();
    await Promise.all([worker(), worker(), worker(), worker()]);
    src.upload = id;
    bar.className = 'obar thin done';
    $('up-count').textContent = `${items.length - failed.length} file · ${fmtBytes(total)}`;
    busyUpload = false;
    await verifySource(true);
    if (failed.length) setSrc(src.ok, `${$('src-state').textContent} · ${failed.length} file không tải lên được`, !src.ok);
  } catch (e) {
    bar.className = 'obar thin failed';
    setSrc(false, '✗ ' + e.message, true);
  } finally {
    busyUpload = false; $('up-again').hidden = false; gate();
  }
}

function pickAgain() { $('pick').value = ''; $('pick').click(); }

// ================================================================ Destination
function dbPath() {
  const folder = $('dst-folder').value.trim().replace(/[\\/]+$/, '');
  return folder ? folder + (folder.includes('\\') ? '\\' : '/') + DB_FILE : '';
}
async function verifyDest() {
  const p = dbPath();
  if (!p) return setDst(false, '');
  setDst(false, 'Đang kiểm tra…');
  try {
    const r = await api('/destination/verify', {kind: 'sqlite', path: p});
    r.ok ? setDst(true, `✓ Lưu vào ${p}`) : setDst(false, '✗ ' + r.message, true);
  } catch (e) { setDst(false, '✗ ' + e.message, true); }
}

// ---- folder picker (folders of the machine running the app, via the API)
let pkPath = '';
async function pkLoad(path) {
  $('pk-err').textContent = '';
  try {
    const r = await api('/fs?path=' + encodeURIComponent(path));
    pkPath = r.path;
    $('pk-path').textContent = r.path;
    $('pk-up').disabled = !r.parent;
    $('pk-up').dataset.p = r.parent;
    $('pk-places').innerHTML = r.places.map(p => `<li><button type="button" data-p="${esc(p.path)}">${esc(p.name)}</button></li>`).join('');
    $('pk-dirs').innerHTML = r.dirs.length
      ? r.dirs.map(d => `<li><button type="button" data-d="${esc(d)}">${esc(d)}</button></li>`).join('')
      : '<li class="none">Không có thư mục con</li>';
    return true;
  } catch (e) { $('pk-err').textContent = '✗ ' + e.message; return false; }
}
const joinPath = (a, b) => a.replace(/[\\/]+$/, '') + (a.includes('\\') ? '\\' : '/') + b;
async function openPicker() {
  $('pk-new').value = '';
  $('picker').showModal();
  if (!await pkLoad($('dst-folder').value.trim())) await pkLoad('');
}

// ================================================================ run
async function proceed() {
  $('proceed').disabled = true;
  try {
    const r = await api('/run', {source: {url: srcValue()}, destination: {kind: 'sqlite', path: dbPath()}});
    erKey = ''; erSel = null; selPath = null; treeKey = ''; docKey = '';
    $('fview').innerHTML = '<p class="empty">Chọn một file bên trái để xem nó được parse thế nào.</p>';
    watch(r.job_id);
    $('detail').scrollIntoView({behavior: 'smooth', block: 'start'});
  } catch (e) {
    setSrc(src.ok, '✗ ' + e.message, true);
  }
}

// ================================================================ flow diagram
const W = 150, H = 62;
const NODES = [
  {k: 'source', x: 10, y: 100, t: 'Source', ep: true},
  {k: 'fetch', x: 196, y: 100, t: 'Lấy file'},
  {k: 'raw', x: 382, y: 100, t: 'Lưu raw'},
  {k: 'inventory', x: 568, y: 100, t: 'Kiểm kê'},
  {k: 'parse', x: 754, y: 100, t: 'Parse'},
  {k: 'schema', x: 1006, y: 14, t: 'Schema SSOT'},
  {k: 'chunk', x: 986, y: 186, t: 'Chunk + index'},
  {k: 'embed', x: 1226, y: 186, t: 'Embedding'},
  {k: 'write', x: 1456, y: 100, t: 'Ghi'},
  {k: 'describe', x: 1666, y: 14, t: 'Mô tả (LLM)'},
  {k: 'dest', x: 1876, y: 100, t: 'Destination', ep: true},
];
const EDGES = [['source', 'fetch'], ['fetch', 'raw'], ['raw', 'inventory'], ['inventory', 'parse'], ['parse', 'schema'], ['parse', 'chunk'],
  ['chunk', 'embed'], ['embed', 'write'], ['schema', 'write'], ['write', 'dest'], ['write', 'describe'], ['describe', 'dest']];
const node = k => NODES.find(n => n.k === k);
function edgePath(a, b) {
  const x1 = a.x + W, y1 = a.y + H / 2, x2 = b.x, y2 = b.y + H / 2, dx = Math.max(30, (x2 - x1) / 2);
  return {d: `M${x1},${y1} C${x1 + dx},${y1} ${x2 - dx},${y2} ${x2 - 6},${y2}`, mx: (x1 + x2) / 2, my: (y1 + y2) / 2};
}
function buildFlow() {
  let out = '<defs><marker id="ah" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="#ff6b1a"/></marker>' +
    '<marker id="ahg" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="#d9cec5"/></marker></defs>';
  for (const [a, b] of EDGES) out += `<path id="e-${a}-${b}" class="ed" d="${edgePath(node(a), node(b)).d}" marker-end="url(#ahg)"/>`;
  for (const [a, b] of EDGES) {
    const p = edgePath(node(a), node(b));
    const dy = {'parse-schema': -10, 'schema-write': -10, 'parse-chunk': 20, 'chunk-embed': -8}[`${a}-${b}`];
    if (dy != null) out += `<text id="l-${a}-${b}" class="el" x="${p.mx}" y="${p.my + dy}" text-anchor="middle"></text>`;
  }
  for (const n of NODES) {
    out += `<g id="n-${n.k}" class="nd${n.ep ? ' ep' : ''}"><rect class="b" x="${n.x}" y="${n.y}" width="${W}" height="${H}" rx="14"/>` +
      `<text class="n" x="${n.x + W - 12}" y="${n.y + 17}" text-anchor="end"></text>` +
      `<text class="t" x="${n.x + 14}" y="${n.y + 24}">${esc(n.t)}</text><text class="s" x="${n.x + 14}" y="${n.y + 43}"></text>` +
      `<rect class="pt" x="${n.x + 14}" y="${n.y + H - 11}" width="${W - 28}" height="4" rx="2" visibility="hidden"/>` +
      `<rect class="pf" x="${n.x + 14}" y="${n.y + H - 11}" width="0" height="4" rx="2" visibility="hidden"/></g>`;
  }
  $('flow').setAttribute('viewBox', '0 0 2036 262');
  $('flow').innerHTML = out;
}
const short = (s, n = 21) => (s = String(s ?? '')).length > n ? s.slice(0, n - 1) + '…' : s;
const host = s => { try { return new URL(/^https?:/i.test(s) ? s : 'http://' + s).host; } catch { return s; } };

function updateFlow(j) {
  const st = Object.fromEntries(j.stages.map(s => [s.key, s]));
  const c = j.counts, flow = j.result.flow || {}, sch = j.result.schema, out = j.result.destination;
  const fetchFailed = j.files.filter(f => f.stage === 'fetch').length;
  const sub = {source: /^https?:|^\d+\.\d+/i.test(j.source) ? host(j.source) : short(j.source),
    dest: out ? `${out.ssot ? fmtN(out.ssot.rows) + ' dòng · ' : ''}${out.chunks} chunk` : 'SQLite'};
  const summary = {
    fetch: s => s.status === 'running' ? `${s.done}/${s.total} file` : `${c.total - fetchFailed}/${c.total} file`,
    raw: () => j.result.raw ? `${j.result.raw.files} file · ${fmtBytes(j.result.raw.bytes)}` : '',
    inventory: () => `${flow.listed ?? c.total} file · ${c.skipped} bỏ qua`,
    parse: s => s.status === 'running' ? `${s.done}/${s.total} file` : `${c.parsed} ok · ${c.failed - fetchFailed} lỗi`,
    schema: () => sch ? `${sch.tables} bảng · ${sch.relations} kết nối` : '',
    chunk: () => j.result.chunks != null ? `${j.result.chunks} chunk` : '',
    embed: () => 'chưa làm',
    write: () => out ? 'đã ghi' : '',
    describe: s => s.status === 'running' ? `${s.done}/${s.total} bảng` : s.status === 'skipped' ? 'không chạy'
      : j.result.refine ? `${j.result.refine.described_tables} bảng có mô tả` : '',
  };
  for (const n of NODES) {
    const g = $('n-' + n.k), s = st[n.k];
    let cls = 'nd' + (n.ep ? ' ep' : ''), text = sub[n.k] || '', num = '';
    if (s) {
      cls += ' ' + s.status;
      num = s.status === 'running' && s.total ? Math.round(100 * s.done / s.total) + '%' : s.seconds != null ? s.seconds + ' s' : '';
      if (s.status !== 'pending') text = summary[n.k](s);
      const show = s.status === 'running' && s.total > 0;
      g.querySelector('.pt').setAttribute('visibility', show ? 'visible' : 'hidden');
      const pf = g.querySelector('.pf');
      pf.setAttribute('visibility', show ? 'visible' : 'hidden');
      pf.setAttribute('width', show ? (W - 28) * s.done / s.total : 0);
    } else if (n.k === 'dest' && j.status === 'done') cls += ' done';
    else if (n.k === 'source' && st.fetch.status !== 'pending') cls += ' done';
    g.setAttribute('class', cls);
    g.querySelector('.s').textContent = short(text);
    g.querySelector('.n').textContent = num;
  }
  const label = {
    'parse-schema': flow.sql != null ? `${flow.sql} file bảng` : '',
    'parse-chunk': flow.doc != null ? `${flow.doc} tài liệu` : '',
    'chunk-embed': j.result.chunks != null ? `${j.result.chunks} chunk` : '',
    'schema-write': sch ? `${sch.tables} bảng` : '',
  };
  for (const [a, b] of EDGES) {
    const target = b === 'dest' ? (a === 'describe' ? st.describe : st.write) : st[b];
    let cls = 'ed';
    const skip = (b === 'embed' || a === 'embed') && st.embed.status === 'skipped' || a === 'schema' && st.schema.status === 'skipped'
      || (a === 'describe' || b === 'describe') && st.describe.status === 'skipped';
    if (skip) cls += ' skip';
    else if (target.status === 'running') cls += ' active';
    else if (target.status === 'failed') cls += ' bad';
    else if ((target.status === 'done' || target.status === 'skipped') && !(b === 'dest' && j.status !== 'done')) cls += ' done';
    const p = $(`e-${a}-${b}`);
    p.setAttribute('class', cls);
    p.setAttribute('marker-end', /done|active/.test(cls) ? 'url(#ah)' : 'url(#ahg)');
    const l = $(`l-${a}-${b}`);
    if (!l) continue;
    l.textContent = label[`${a}-${b}`] || '';
    l.setAttribute('class', 'el' + (skip ? ' mute' : ''));
  }
}

// ================================================================ tabs
function openTab(name) {
  for (const t of ['files', 'er', 'doc', 'log']) {
    $('t-' + t).setAttribute('aria-selected', String(t === name));
    $('p-' + t).hidden = t !== name;
  }
}

// ================================================================ file tree
let lastJob = null, filter = 'all', treeKey = '', selPath = null, selStatus = '';
const expanded = new Set();
const STATUS = {pending: 'chờ', downloaded: 'đã tải', parsing: 'đang parse', parsed: 'thành công', failed: 'lỗi',
  duplicate: 'trùng', unsupported: 'chưa hỗ trợ'};
const ROUTE = {sql: 'bảng', doc: 'văn bản'};

function keep(f, q) {
  if (q && !f.path.toLowerCase().includes(q)) return false;
  return filter === 'all' || (filter === 'failed' && f.status === 'failed') ||
    (filter === 'skipped' && (f.status === 'duplicate' || f.status === 'unsupported')) ||
    (filter === 'sql' && f.route === 'sql') || (filter === 'doc' && f.route === 'doc');
}

function buildTree(files) {
  const root = {dirs: new Map(), files: [], n: 0, bad: 0, path: ''};
  for (const f of files) {
    let d = root;
    const parts = f.path.split('/');
    for (const p of parts.slice(0, -1)) {
      if (!d.dirs.has(p)) d.dirs.set(p, {dirs: new Map(), files: [], n: 0, bad: 0, path: (d.path ? d.path + '/' : '') + p});
      d = d.dirs.get(p);
      d.n++;
      if (f.status === 'failed') d.bad++;
    }
    d.files.push(f);
  }
  return root;
}

function treeHtml(d, openAll) {
  let h = '';
  for (const [name, sub] of [...d.dirs].sort((a, b) => a[0].localeCompare(b[0]))) {
    const open = openAll || expanded.has(sub.path);
    h += `<li role="treeitem" aria-expanded="${open}"><button type="button" class="r" data-dir="${esc(sub.path)}" aria-expanded="${open}">` +
      `<span class="car" aria-hidden="true">▶</span><span class="nm">${esc(name)}</span>` +
      `<span class="ct">${sub.n}${sub.bad ? ` · <b>${sub.bad} lỗi</b>` : ''}</span></button>` +
      (open ? `<ul role="group">${treeHtml(sub, openAll)}</ul>` : '') + '</li>';
  }
  for (const f of d.files.sort((a, b) => a.path.localeCompare(b.path))) {
    h += `<li role="treeitem"><button type="button" class="r" data-file="${esc(f.path)}" aria-selected="${f.path === selPath}" title="${esc(f.path)}">` +
      `<span class="dotst ${esc(f.status)}" aria-hidden="true"></span><span class="nm">${esc(f.path.split('/').pop())}</span>` +
      `<span class="ct">${esc(f.status === 'parsed' ? ROUTE[f.route] || '' : STATUS[f.status] || f.status)}</span></button></li>`;
  }
  return h;
}

function renderTree() {
  if (!lastJob) return;
  const q = $('f-search').value.trim().toLowerCase();
  const files = lastJob.files.filter(f => keep(f, q));
  const key = files.map(f => f.path + ':' + f.status).join('|') + `#${filter}#${q}#${selPath}#${[...expanded].join(',')}`;
  if (key === treeKey) return;
  treeKey = key;
  const tree = $('tree'), top = tree.scrollTop;
  tree.innerHTML = files.length ? treeHtml(buildTree(files), !!q || filter !== 'all') : '<li class="empty">Không có file nào</li>';
  tree.scrollTop = top;
}

// ================================================================ one file: how it was parsed
const cell = v => v === null || v === undefined || v === '' ? '<td class="nul">–</td>'
  : typeof v === 'number' ? `<td class="num">${esc(v.toLocaleString('vi-VN'))}</td>` : `<td title="${esc(v)}">${esc(v)}</td>`;

function gridHtml(cols, types, rows, total) {
  const head = cols.map((c, i) => `<th>${esc(c)}${types && types[i] ? `<small>${esc(types[i])}</small>` : ''}</th>`).join('');
  const body = rows.map(r => `<tr>${cols.map((_, i) => cell(r[i])).join('')}</tr>`).join('');
  const more = total > rows.length ? `<p class="hint" style="margin-top:6px">… và ${fmtN(total - rows.length)} dòng nữa</p>` : '';
  return `<div class="grid"><table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>${more}`;
}

function chain(items) {
  return '<div class="chain">' + items.map(([cls, small, big]) => `<div class="c ${cls}"><small>${esc(small)}</small><b>${esc(big)}</b></div>`)
    .join('<span class="a" aria-hidden="true">→</span>') + '</div>';
}

async function selectFile(path) {
  selPath = path;
  renderTree();
  const row = lastJob.files.find(f => f.path === path) || {};
  selStatus = row.status || '';
  try {
    const d = await api(`/jobs/${lastJob.id}/file?path=${encodeURIComponent(path)}`);
    if (selPath === path) $('fview').innerHTML = fileHtml(d, row);
  } catch (e) {
    $('fview').innerHTML = `<p class="errbox">${esc(e.message)}</p>`;
  }
}

function fileHtml(d, row) {
  const name = d.path.split('/').pop();
  const status = row.status || d.status;
  let h = `<div class="fv-head"><div style="flex:1"><h4>${esc(name)}</h4><div class="fv-path">${esc(d.path)}</div></div>` +
    `<span class="st ${esc(status)}">${esc(STATUS[status] || status)}</span></div>`;
  const first = ['', (d.format || name.split('.').pop() || '').toUpperCase(), d.size != null ? fmtBytes(d.size) : 'file'];
  if (status === 'failed') {
    return h + chain([first, ['bad', row.stage === 'fetch' ? 'Lấy file' : 'Parse', 'Lỗi']]) +
      `<p class="errbox">${esc(row.error || d.error || 'Lỗi không rõ')}</p>`;
  }
  if (status === 'duplicate') return h + chain([first, ['mute', 'Kiểm kê', 'Trùng, bỏ qua']]) + `<p class="why">${esc(row.detail || '')}</p>`;
  if (status === 'unsupported') return h + chain([first, ['mute', 'Kiểm kê', 'Chưa hỗ trợ']]) + `<p class="why">${esc(row.detail || '')}</p>`;
  if (status !== 'parsed') return h + chain([first, ['mute', 'Parse', 'Đang chờ…']]);

  const why = d.reason && d.reason.length ? `<p class="why">Vì sao chọn nhánh này: ${esc(d.reason.join('; '))}</p>` : '';
  if (d.route === 'sql') {
    const tables = d.tables || [];
    const rows = tables.reduce((s, t) => s + (t.rows || 0), 0);
    const fate = d.ssot || {into: [], notes: []};
    const note = fate.notes[0];
    const last = fate.into.length ? ['ok', 'Vào SSOT', fate.into.map(i => i.table).join(', ')]
      : note && note.kind === 'superseded' ? ['mute', 'SSOT', 'Bản cũ, bị thay'] : ['mute', 'SSOT', 'Trùng dòng, đã bỏ'];
    h += chain([first, ['hl', 'Nhánh', 'Bảng (SQL)'], ['', 'Parse', `${tables.length} bảng · ${fmtN(rows)} dòng`], last]) + why;
    for (const t of tables) {
      h += `<div class="fv-sec"><h5>${esc(t.caption || t.name)}<span>${fmtN(t.rows)} dòng · ${t.columns.length} cột${t.sources.length ? ' · vùng ' + esc(t.sources.join(', ')) : ''}</span></h5>` +
        gridHtml(t.columns, t.types, t.preview, t.rows) + '</div>';
    }
    h += '<div class="fv-sec"><h5>Đi vào bảng SSOT</h5>';
    if (fate.into.length) {
      h += '<div class="into">' + fate.into.map(i => `<button type="button" class="t" data-table="${esc(i.table)}">${esc(i.table)} · ${fmtN(i.rows)} dòng</button>`).join('') + '</div>';
    } else if (note && note.kind === 'superseded') {
      h += `<p class="why">Có bản mới hơn nên không dùng dữ liệu file này: <button type="button" class="link" style="margin:0" data-goto="${esc(note.by)}">${esc(note.by)}</button></p>`;
    } else {
      h += '<p class="why">Mọi dòng của file này đã có ở file khác (ví dụ file tổng hợp gõ lại), nên không thêm dòng mới.</p>';
    }
    return h + '</div>';
  }
  // documents
  const docTables = d.doc_tables || [];
  h += chain([first, ['hl', 'Nhánh', 'Văn bản'],
    ['', 'Parse', `${(d.outline || []).length} mục · ${docTables.length} bảng${d.pages ? ` · ${d.pages} trang` : ''}`],
    ['ok', 'Chunk', `${d.chunks || 0} chunk`]]) + why;
  if (d.outline && d.outline.length) {
    h += '<div class="fv-sec"><h5>Cấu trúc tài liệu</h5><ul class="outline">' +
      d.outline.map(s => `<li style="padding-left:${12 + 16 * Math.max(0, s.level - 1)}px"><span>${esc(s.heading)}</span>` +
        (s.tables ? `<span class="tg">${s.tables} bảng</span>` : '') + `<span class="pg">${s.page ? 'tr. ' + s.page : ''}</span></li>`).join('') + '</ul></div>';
  }
  for (const t of docTables.slice(0, 4)) {
    const cols = (t.header[0] || (t.rows[0] || []).map((_, i) => `cột ${i + 1}`)).map(String);
    h += `<div class="fv-sec"><h5>${esc(t.caption || 'Bảng ' + t.id)}<span>${fmtN(t.total_rows)} dòng</span></h5>${gridHtml(cols, null, t.rows, t.total_rows)}</div>`;
  }
  if (d.chunk_preview && d.chunk_preview.length) {
    h += `<div class="fv-sec"><h5>Chunk<span>${d.chunks} đoạn${d.chunks > d.chunk_preview.length ? `, hiện ${d.chunk_preview.length} đoạn đầu` : ''}</span></h5><div class="chunks">` +
      d.chunk_preview.map((c, i) => `<div class="chunk"><small>#${i + 1} · ${esc(c.section || '(không tiêu đề)')}${c.page ? ' · tr. ' + c.page : ''} · ${c.chars} ký tự</small><p>${esc(c.text)}</p></div>`).join('') + '</div></div>';
  }
  return h;
}

// ================================================================ tables and their foreign keys
// Layered layout: parent tables to the right of the tables that point to them. A foreign key
// that skips a column gets a reserved slot in each column it crosses, so it never runs over a
// card; the order inside each column follows the neighbours (fewer crossings).
const TW = 230, HEAD = 34, ROW = 20, MAXC = 8, GX = 110, GY = 24, SLOT = 12, PAD = 16, TOP = 40;
let erKey = '', erSel = null;

function cardOf(t) {
  const keys = t.cols.filter(c => c[2]), rest = t.cols.filter(c => !c[2] && !c[0].startsWith('_'));
  const list = [...keys, ...rest].slice(0, MAXC);
  return {list, more: keys.length + rest.length - list.length, badges: Math.max(0, ...list.map(c => c[2].length)),
    h: HEAD + ROW * list.length + (keys.length + rest.length > list.length ? ROW : 0) + 8};
}

function layoutER(g) {
  const T = Object.fromEntries(g.tables.map(t => [t.name, t]));
  const rels = g.relations.filter(r => T[r.t] && T[r.rt] && r.t !== r.rt);
  const parents = {};
  rels.forEach(r => (parents[r.t] ||= new Set()).add(r.rt));
  const depth = {};
  const dep = (t, seen = new Set()) => {
    if (depth[t] != null) return depth[t];
    if (seen.has(t)) return 0;
    seen.add(t);
    const ps = [...(parents[t] || [])];
    return depth[t] = ps.length ? 1 + Math.max(...ps.map(p => dep(p, seen))) : 0;
  };
  const linked = g.tables.filter(t => rels.some(r => r.t === t.name || r.rt === t.name));
  linked.forEach(t => dep(t.name));
  const maxD = Math.max(0, ...linked.map(t => depth[t.name]));
  const colOf = n => maxD - depth[n];

  const N = {}, cols = Array.from({length: maxD + 1}, () => []);
  for (const t of [...linked].sort((a, b) => b.rows - a.rows)) {
    const c = cardOf(t);
    N[t.name] = {col: colOf(t.name), h: c.h, real: true, card: c};
    cols[colOf(t.name)].push(t.name);
  }
  const chains = rels.map((r, i) => {
    const ids = [r.t];
    for (let c = colOf(r.t) + 1; c < colOf(r.rt); c++) {
      const id = `~${i}~${c}`;
      N[id] = {col: c, h: SLOT, real: false};
      cols[c].push(id);
      ids.push(id);
    }
    ids.push(r.rt);
    return {r, ids};
  });
  const nb = {};
  for (const {ids} of chains) for (let k = 0; k + 1 < ids.length; k++) {
    (nb[ids[k]] ||= []).push(ids[k + 1]);
    (nb[ids[k + 1]] ||= []).push(ids[k]);
  }
  for (let sweep = 0; sweep < 8; sweep++) {
    const back = sweep % 2 === 1;
    const order = back ? [...cols.keys()].reverse() : [...cols.keys()];
    for (const c of order) {
      const side = back ? c + 1 : c - 1;
      if (side < 0 || side > maxD) continue;
      const pos = {};
      cols.forEach(col => col.forEach((id, i) => pos[id] = i));
      const bary = {};
      for (const id of cols[c]) {
        const ns = (nb[id] || []).filter(n => N[n].col === side);
        bary[id] = ns.length ? ns.reduce((s, n) => s + pos[n], 0) / ns.length : pos[id];
      }
      cols[c].sort((x, y) => bary[x] - bary[y]);
    }
  }
  const gap = id => N[id].real ? GY : 8;
  cols.forEach(c => { let y = TOP; for (const id of c) { N[id].y = y; y += N[id].h + gap(id); } });
  for (let it = 0; it < 6; it++) {
    for (const c of cols) {
      let floor = TOP;
      for (const id of c) {
        const ns = nb[id] || [];
        const want = ns.length ? ns.reduce((s, n) => s + N[n].y + N[n].h / 2, 0) / ns.length - N[id].h / 2 : N[id].y;
        N[id].y = Math.max(floor, (N[id].y + want) / 2);
        floor = N[id].y + N[id].h + gap(id);
      }
    }
  }
  const minY = Math.min(...Object.values(N).map(n => n.y));
  for (const id in N) { N[id].y += TOP - minY; N[id].x = PAD + N[id].col * (TW + GX); }
  let bottom = Math.max(TOP, ...Object.values(N).map(n => n.y + n.h));

  const alone = g.tables.filter(t => !N[t.name]).sort((a, b) => b.rows - a.rows);
  const perRow = Math.max(3, maxD + 1);
  let aloneTop = null;
  if (alone.length) {
    aloneTop = linked.length ? bottom + 36 : PAD;
    let x = PAD, y = aloneTop + 22, rowH = 0;
    alone.forEach((t, i) => {
      if (i && i % perRow === 0) { x = PAD; y += rowH + GY; rowH = 0; }
      const c = cardOf(t);
      N[t.name] = {x, y, h: c.h, real: true, card: c};
      rowH = Math.max(rowH, c.h);
      x += TW + GX;
    });
    bottom = y + rowH;
  }
  return {N, chains, width: Math.max(...Object.values(N).map(n => n.x + TW)) + PAD, height: bottom + PAD,
    aloneTop, hasLinked: linked.length > 0};
}

function anchorY(n, col) {
  const i = n.card.list.findIndex(c => c[0] === col);
  return n.y + (i < 0 ? HEAD / 2 : HEAD + ROW * i + ROW / 2);
}

function drawER(g) {
  const L = layoutER(g), svg = $('er');
  svg.setAttribute('viewBox', `0 0 ${L.width} ${L.height}`);
  svg.style.width = '100%';
  svg.style.maxWidth = L.width + 'px';
  svg.style.minWidth = Math.min(L.width, 900) + 'px';
  let edges = '', cards = '', marks = '';
  for (const {r, ids} of L.chains) {
    const a = L.N[r.t], b = L.N[r.rt];
    // points: start, (slot in, slot out) for each crossed column, end
    const pts = [[a.x + TW, anchorY(a, r.c)]];
    for (const id of ids.slice(1, -1)) { const s = L.N[id], y = s.y + SLOT / 2; pts.push([s.x, y], [s.x + TW, y]); }
    pts.push([b.x - 7, anchorY(b, r.rc)]);
    let d = `M${pts[0][0]},${pts[0][1]}`;
    for (let k = 1; k < pts.length; k++) {
      const [x0, y0] = pts[k - 1], [x1, y1] = pts[k];
      if (k % 2 === 0) { d += ` L${x1},${y1}`; continue; }        // straight through a reserved slot
      const dx = Math.max(20, (x1 - x0) / 2);
      d += ` C${x0 + dx},${y0} ${x1 - dx},${y1} ${x1},${y1}`;
    }
    const tag = `data-a="${esc(r.t)}" data-b="${esc(r.rt)}"`;
    const pct = (r.match * 100).toFixed(r.match >= 0.995 ? 0 : 1) + '%';
    edges += `<path class="fk${r.enforced ? '' : ' cand'}" ${tag} d="${d}"><title>${esc(`${r.t}.${r.c} → ${r.rt}.${r.rc} (${pct} dòng khớp)`)}</title></path>`;
    const [ex, ey] = pts[pts.length - 1];
    marks += `<path class="fkend" ${tag} d="M${ex},${ey - 4.5} L${ex + 7},${ey} L${ex},${ey + 4.5} z"/>` +
      `<circle class="fkend" ${tag} cx="${pts[0][0]}" cy="${pts[0][1]}" r="3"/>`;
    if (r.match < 0.995) marks += `<text class="fkw" ${tag} x="${pts[0][0] + 8}" y="${pts[0][1] - 5}">${pct}</text>`;
  }
  for (const t of g.tables) {
    const n = L.N[t.name], c = n.card, x = n.x, y = n.y;
    const nameX = x + 12 + c.badges * 24;
    let rows = '';
    c.list.forEach(([name, type, flag, desc], i) => {
      const cy = y + HEAD + ROW * i + ROW / 2;
      [...flag].forEach((k, bi) => {
        const cls = k === 'P' ? 'kp' : 'kf', bx = x + 10 + bi * 24;
        rows += `<rect class="${cls}" x="${bx}" y="${cy - 7}" width="21" height="14" rx="4"/>` +
          `<text class="${cls}" x="${bx + 10.5}" y="${cy + 3.5}" text-anchor="middle">${k}K</text>`;
      });
      rows += `<text class="cn" x="${nameX}" y="${cy + 4}">${esc(short(name, c.badges > 1 ? 16 : 19))}<title>${esc(name + (desc ? ': ' + desc : ''))}</title></text>` +
        `<text class="ct" x="${x + TW - 12}" y="${cy + 4}" text-anchor="end">${esc(type)}</text>`;
    });
    if (c.more > 0) rows += `<text class="more" x="${x + 12}" y="${y + HEAD + ROW * c.list.length + ROW / 2 + 4}">+ ${c.more} cột khác</text>`;
    cards += `<g class="tb" data-t="${esc(t.name)}" tabindex="0" role="button" aria-label="${esc(`Bảng ${t.name}, ${t.rows} dòng${t.desc ? '. ' + t.desc : ''}`)}">` +
      (t.desc ? `<title>${esc(t.name + ': ' + t.desc)}</title>` : '') +
      `<rect class="b" x="${x}" y="${y}" width="${TW}" height="${n.h}" rx="12"/>` +
      `<path class="h" d="M${x + 1},${y + HEAD} V${y + 12} a11,11 0 0 1 11,-11 H${x + TW - 12} a11,11 0 0 1 11,11 V${y + HEAD} z"/>` +
      `<text class="tn" x="${x + 12}" y="${y + 22}">${esc(short(t.name, 20))}<title>${esc(t.name + (t.desc ? ": " + t.desc : ""))}</title></text>` +
      `<text class="tr" x="${x + TW - 12}" y="${y + 22}" text-anchor="end">${fmtN(t.rows)} dòng</text>${rows}</g>`;
  }
  let labels = '';
  if (L.hasLinked) labels += `<text class="grp" x="${PAD}" y="${PAD + 8}">BẢNG CÓ KẾT NỐI · MŨI TÊN TỪ BẢNG CON SANG BẢNG CHA</text>`;
  if (L.aloneTop != null) labels += `<text class="grp" x="${PAD}" y="${L.aloneTop + 8}">BẢNG ĐỘC LẬP</text>`;
  svg.innerHTML = labels + edges + cards + marks;
  for (const el of svg.querySelectorAll('.tb')) {
    const pick = () => { erSel = erSel === el.dataset.t ? null : el.dataset.t; focusER(); };
    el.addEventListener('click', pick);
    el.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); pick(); } });
  }
  focusER();
}

function focusER() {
  const svg = $('er');
  svg.classList.toggle('focus', !!erSel);
  for (const el of svg.querySelectorAll('[data-a]')) el.classList.toggle('on', el.dataset.a === erSel || el.dataset.b === erSel);
  const linked = new Set([erSel]);
  for (const el of svg.querySelectorAll('.fk.on')) { linked.add(el.dataset.a); linked.add(el.dataset.b); }
  for (const el of svg.querySelectorAll('.tb')) { el.classList.toggle('on', linked.has(el.dataset.t)); el.classList.toggle('sel', el.dataset.t === erSel); }
}

function showTable(name) {
  openTab('er');
  erSel = name;
  focusER();
  const el = [...$('er').querySelectorAll('.tb')].find(e => e.dataset.t === name);
  if (el) el.scrollIntoView({behavior: 'smooth', block: 'center', inline: 'center'});
}

// ================================================================ detail
// ================================================================ schema as Markdown
let docKey = '', docBusy = false;
// Markdown written by app/schemadoc.py: headings, paragraphs, lists, tables, `code`, _em_
const inline = s => esc(s).replace(/`([^`]+)`/g, '<code>$1</code>').replace(/(^|\s)_([^_]+)_(?=\s|$)/g, '$1<em>$2</em>');
function mdHtml(md) {
  const out = [], lines = md.split('\n');
  for (let i = 0; i < lines.length; i++) {
    const l = lines[i];
    if (!l.trim()) continue;
    if (l.startsWith('## ')) out.push(`<h2>${inline(l.slice(3))}</h2>`);
    else if (l.startsWith('- ')) {
      const items = [];
      for (; i < lines.length && lines[i].startsWith('- '); i++) items.push(`<li>${inline(lines[i].slice(2))}</li>`);
      i--; out.push(`<ul>${items.join('')}</ul>`);
    } else if (l.startsWith('|')) {
      const rows = [];
      for (; i < lines.length && lines[i].startsWith('|'); i++) rows.push(lines[i].slice(1, -1).split('|').map(c => c.trim()));
      i--;
      const [head, , ...body] = rows;
      out.push(`<div class="tw"><table><thead><tr>${head.map(c => `<th>${inline(c)}</th>`).join('')}</tr></thead><tbody>`
        + body.map(r => `<tr>${r.map(c => c ? `<td>${inline(c)}</td>` : '<td class="nul">–</td>').join('')}</tr>`).join('')
        + '</tbody></table></div>');
    } else out.push(`<p>${inline(l)}</p>`);
  }
  return out.join('');
}

async function loadDoc(j) {
  const st = j.stages.find(s => s.key === 'describe') || {};
  const key = j.id + ':' + (j.result.graph_rev || 0) + ':' + st.status;
  const wait = st.status === 'running' || (st.status === 'pending' && j.status === 'running');
  if (wait) $('doc-state').textContent =
    `Schema đã có. LLM đang viết tên và mô tả${st.detail ? ' (' + st.detail + ')' : ''}: xong sẽ tự hiện ở đây.`;
  if (docKey === key || docBusy) return;
  docBusy = true;
  try {
    const d = await api('/jobs/' + j.id + '/schema');
    docKey = key;
    const n = d.tables.filter(t => t.described).length;
    if (!wait) $('doc-state').textContent = `${d.tables.length} bảng · ${n} bảng có mô tả`
      + (n < d.tables.length && st.status === 'skipped' ? ` (bước mô tả bị bỏ qua: ${st.detail})` : '')
      + '. Lưu trong dp_schema_docs (Markdown) và dp_catalog.';
    $('doc-dl').href = '/api/jobs/' + j.id + '/schema.md';
    $('doc-toc').innerHTML = d.tables.map(t =>
      `<a href="#" data-t="${esc(t.name)}" class="${t.described ? '' : 'wait'}" title="${t.described ? 'có mô tả' : 'chưa có mô tả'}"><span class="dot"></span>${esc(t.name)}</a>`).join('');
    $('doc-body').innerHTML = d.tables.map(t =>
      `<article class="doccard${t.described ? '' : ' wait'}" id="doc-${esc(t.name)}">${mdHtml(t.markdown)}</article>`).join('');
  } catch (e) { /* asked again on the next poll */ } finally { docBusy = false; }
}

const JOB = {running: 'Đang chạy', done: 'Hoàn tất', failed: 'Dừng vì lỗi'};
const fmtSec = s => s < 60 ? `${Math.round(s)} giây` : `${Math.floor(s / 60)} phút ${Math.round(s % 60)} giây`;

function render(j) {
  const first = !lastJob || lastJob.id !== j.id;
  lastJob = j;
  $('detail').hidden = false;
  $('job-status').textContent = JOB[j.status] || j.status;
  $('job-status').className = 'pill ' + j.status;
  $('job-time').textContent = fmtSec((j.finished || Date.now() / 1000) - j.started);
  $('job-route').textContent = `${j.source}  →  ${j.destination}` + (j.error ? `  ·  ${j.error}` : '');
  const pct = Math.round(j.progress);
  $('pct').textContent = pct + '%';
  const running = j.stages.find(s => s.status === 'running');
  $('pct-label').textContent = j.status === 'running' ? (running ? `${running.label}…` : '') : JOB[j.status];
  $('bar').className = 'obar ' + j.status;
  $('bar').firstElementChild.style.width = pct + '%';
  $('bar').setAttribute('aria-valuenow', pct);
  for (const k of ['total', 'parsed', 'failed', 'skipped', 'remaining']) $('c-' + k).textContent = fmtN(j.counts[k]);
  updateFlow(j);
  if (first) { expanded.clear(); buildTree(j.files).dirs.forEach(s => expanded.add(s.path)); }
  renderTree();
  if (selPath) {
    const row = j.files.find(f => f.path === selPath);
    if (row && row.status !== selStatus) selectFile(selPath);
  }
  const g = j.result.graph;
  $('er-wrap').hidden = !g;
  $('er-empty').hidden = !!g;
  const gKey = j.id + ':' + (j.result.graph_rev || 0);      // drawn again when step 8b renames / describes
  if (g && erKey !== gKey) { erKey = gKey; drawER(g); }
  $('doc-wrap').hidden = !g;
  $('doc-empty').hidden = !!g;
  if (g) loadDoc(j);
  const log = $('log'), atEnd = log.scrollTop + log.clientHeight >= log.scrollHeight - 8;
  log.textContent = j.log.map(([t, m]) => `${t}  ${m}`).join('\n');
  if (atEnd) log.scrollTop = log.scrollHeight;
}

function watch(id) {
  clearInterval(poll);
  const tick = async () => {
    try {
      const j = await api('/jobs/' + id);
      render(j);
      if (j.status !== 'running') { clearInterval(poll); poll = null; gate(); }
    } catch (e) { clearInterval(poll); poll = null; gate(); }
  };
  poll = setInterval(tick, 700);
  gate();
  tick();
}

// ================================================================ events
buildFlow();
document.querySelectorAll('.seg button').forEach(b => b.addEventListener('click', () => setMode(b.dataset.mode)));
const drop = $('drop');
drop.addEventListener('click', pickAgain);
drop.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); pickAgain(); } });
$('up-again').addEventListener('click', pickAgain);
$('pick').addEventListener('change', () => {
  const list = [...$('pick').files].map(f => ({file: f, rel: f.webkitRelativePath || f.name}));
  if (list.length) uploadFolder(list);
});
['dragenter', 'dragover'].forEach(ev => drop.addEventListener(ev, e => { e.preventDefault(); drop.classList.add('over'); }));
['dragleave', 'drop'].forEach(ev => drop.addEventListener(ev, () => drop.classList.remove('over')));
drop.addEventListener('drop', async e => {
  e.preventDefault();
  const entries = [...e.dataTransfer.items].map(i => i.webkitGetAsEntry && i.webkitGetAsEntry()).filter(Boolean);
  const list = [];
  if (entries.length) for (const en of entries) await entriesOf(en, '', list);
  else [...e.dataTransfer.files].forEach(f => list.push({file: f, rel: f.name}));
  if (list.length) uploadFolder(list);
});
$('src-url').addEventListener('input', () => setSrc(false, ''));
$('src-url').addEventListener('keydown', e => { if (e.key === 'Enter') verifySource(); });
$('src-verify').addEventListener('click', () => verifySource());

$('dst-folder').addEventListener('input', () => setDst(false, ''));
$('dst-folder').addEventListener('change', verifyDest);
$('dst-pick').addEventListener('click', openPicker);
$('pk-up').addEventListener('click', () => pkLoad($('pk-up').dataset.p));
$('pk-places').addEventListener('click', e => { const b = e.target.closest('button'); if (b) pkLoad(b.dataset.p); });
$('pk-dirs').addEventListener('click', e => { const b = e.target.closest('button'); if (b) pkLoad(joinPath(pkPath, b.dataset.d)); });
$('pk-mk').addEventListener('click', async () => {
  const name = $('pk-new').value.trim();
  if (!name) return $('pk-new').focus();
  try { const r = await api('/fs/mkdir', {path: pkPath, name}); $('pk-new').value = ''; await pkLoad(r.path); }
  catch (e) { $('pk-err').textContent = '✗ ' + e.message; }
});
$('pk-new').addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); $('pk-mk').click(); } });
$('pk-ok').addEventListener('click', () => { $('dst-folder').value = pkPath; $('picker').close(); verifyDest(); });

$('proceed').addEventListener('click', proceed);
$('doc-toc').addEventListener('click', e => {
  const a = e.target.closest('a[data-t]');
  if (!a) return;
  e.preventDefault();
  document.getElementById('doc-' + a.dataset.t)?.scrollIntoView({behavior: 'smooth', block: 'start'});
});
for (const t of ['files', 'er', 'doc', 'log']) $('t-' + t).addEventListener('click', () => openTab(t));
$('f-search').addEventListener('input', renderTree);
document.querySelectorAll('.flt button').forEach(b => b.addEventListener('click', () => {
  filter = b.dataset.f;
  document.querySelectorAll('.flt button').forEach(x => x.setAttribute('aria-pressed', String(x === b)));
  renderTree();
}));
$('tree').addEventListener('click', e => {
  const b = e.target.closest('button');
  if (!b) return;
  if (b.dataset.dir != null) {
    expanded.has(b.dataset.dir) ? expanded.delete(b.dataset.dir) : expanded.add(b.dataset.dir);
    renderTree();
  } else if (b.dataset.file) selectFile(b.dataset.file);
});
$('fview').addEventListener('click', e => {
  const b = e.target.closest('button');
  if (!b) return;
  if (b.dataset.table) showTable(b.dataset.table);
  else if (b.dataset.goto) {
    const parts = b.dataset.goto.split('/');
    for (let i = 1; i < parts.length; i++) expanded.add(parts.slice(0, i).join('/'));
    selectFile(b.dataset.goto);
  }
});

// ================================================================ start
(async () => {
  let cfg = {};
  try { cfg = await api('/config'); } catch (e) { /* first run */ }
  $('dst-pick').hidden = cfg.local === false;
  const p = (cfg.destination || {}).path || '';
  $('dst-folder').value = p.endsWith(DB_FILE) ? p.slice(0, -DB_FILE.length).replace(/[\\/]+$/, '') : 'runs/output';
  verifyDest();
  const s = cfg.source || '';
  if (s.startsWith('upload:')) {
    src.upload = s.slice(7);
    $('drop').hidden = true; $('up').hidden = false;
    $('up-name').textContent = 'Thư mục đã tải lên lần trước';
    $('up-bar').className = 'obar thin done';
    $('up-bar').firstElementChild.style.width = '100%';
    verifySource(true);
  } else if (s) {
    $('src-url').value = s;
    setMode('link');
  }
  try {
    const j = await api('/jobs/latest');
    if (j.id) j.status === 'running' ? watch(j.id) : render(j);
  } catch (e) { /* no job yet */ }
})();

// ================================================================ pages: Nạp dữ liệu | Tài liệu
function showPage() {
  const docs = location.hash.startsWith('#docs');
  const q = new URLSearchParams(location.hash.split('?')[1] || '').get('q');
  $('page-ingest').hidden = docs;
  $('page-docs').hidden = !docs;
  $(docs ? 'nav-docs' : 'nav-ingest').setAttribute('aria-current', 'page');
  $(docs ? 'nav-ingest' : 'nav-docs').removeAttribute('aria-current');
  if (docs) $('s-q').focus();
  if (docs && q && q !== $('s-q').value) { $('s-q').value = q; runSearch(); }
}
window.addEventListener('hashchange', showPage);

const ROUTE_TAG = {sql: 'Bảng tính', doc: 'Văn bản'};
function hitHtml(f) {
  const cut = f.path.lastIndexOf('/');
  const dir = cut >= 0 ? f.path.slice(0, cut) : '', name = f.path.slice(cut + 1);
  const tags = (f.route ? `<span class="tg ${esc(f.route)}">${ROUTE_TAG[f.route] || esc(f.route)}</span>` : '') +
    (f.format ? `<span class="tg">${esc(f.format)}</span>` : '') +
    (f.status && f.status !== 'parsed' ? `<span class="tg">${f.status === 'unsupported' ? 'chưa đọc được nội dung' : esc(f.status)}</span>` : '');
  const count = f.hits ? `${fmtN(f.hits)} chỗ khớp` : 'khớp tên file';
  const snips = f.snippets.map(x => `<li><small>${esc(x.section || '')}${x.page ? ' · tr. ' + x.page : ''}</small>` +
    `${esc(x.before)}<mark>${esc(x.match)}</mark>${esc(x.after)}</li>`).join('');
  return `<li class="hit"><div class="hd"><a class="nm" href="/api/raw?path=${encodeURIComponent(f.path)}" target="_blank" rel="noopener">${esc(name)}</a>` +
    `${tags}<span class="n">${count}</span></div>${dir ? `<div class="dir">${esc(dir)}</div>` : ''}` +
    (snips ? `<ul>${snips}</ul>` : '') + '</li>';
}

let searching = 0;
async function runSearch(ev) {
  ev?.preventDefault();
  const q = $('s-q').value.trim();
  const st = $('s-state');
  if (q.length < 2) { st.className = 'state bad'; st.textContent = 'Gõ ít nhất 2 ký tự'; return; }
  const me = ++searching;
  history.replaceState(null, '', '#docs?q=' + encodeURIComponent(q));     // a link to these results
  st.className = 'state'; st.textContent = 'Đang tìm…';
  $('s-go').disabled = true;
  try {
    const t0 = performance.now();
    const r = await fetch('/api/search?q=' + encodeURIComponent(q));
    const d = await r.json();
    if (me !== searching) return;
    if (!r.ok) throw new Error(d.detail || r.statusText);
    const ms = Math.round(performance.now() - t0);
    st.className = 'state ' + (d.total_files ? 'ok' : 'bad');
    st.textContent = d.total_files
      ? `${fmtN(d.total_files)} file có chứa “${q}” · ${fmtN(d.total_hits)} chỗ khớp · ${ms} ms` +
        (d.files.length < d.total_files ? ` (hiện ${d.files.length} file đầu)` : '')
      : `Không có file nào chứa “${q}”`;
    $('s-results').innerHTML = d.files.map(hitHtml).join('');
  } catch (e) {
    st.className = 'state bad'; st.textContent = e.message;
    $('s-results').innerHTML = '';
  } finally {
    if (me === searching) $('s-go').disabled = false;
  }
}
$('s-form').addEventListener('submit', runSearch);

showPage();
}
