const CLASSES = [
  { label: 'Spliced', color: '#42688e' },
  { label: 'Retention-specific', color: '#397453' },
  { label: 'Other retained', color: '#9a6027' },
];
const WIDTH = 1184;
const LEFT = 248;
const RIGHT = 1085;
const TOP = 34;
const ROW = 26;
const format = new Intl.NumberFormat('en-US').format;
const sum = values => values.reduce((total, value) => total + value, 0);
const escape = value => String(value).replace(/[&<>"']/g, char => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
const ratio = (numerator, denominator) => denominator ? numerator / denominator : null;
const metric = value => value === null ? '—' : value.toFixed(3);

export function summarize(event) {
  const counts = event.totals;
  const [spliced, specific, other] = counts;
  const retained = specific + other;
  const informative = spliced + retained;
  return {counts, informative, groups: event.patterns, retained, irRatio: ratio(retained, informative), specificity: ratio(specific, retained)};
}

function intervals(positions, offset = 0) {
  const result = [];
  for (let i = 0; i < positions.length; i += 2) result.push([positions[i] + offset, positions[i + 1] + offset]);
  return result;
}

function axisTicks(start, end) {
  const rough = (end - start) / 7;
  const unit = 10 ** Math.floor(Math.log10(rough));
  const step = Math.max(1, [1, 2, 5, 10].find(value => value * unit >= rough) * unit);
  const ticks = [];
  for (let tick = Math.ceil((start + 1) / step) * step; tick <= end; tick += step) ticks.push(tick);
  return ticks;
}

function text(x, y, value, options = '') {
  return `<text x="${x}" y="${y}" ${options}>${escape(value)}</text>`;
}

function line(x1, y1, x2, y2, color, options = '') {
  return `<line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" stroke="${color}" ${options}/>`;
}

function rect(x, y, width, height, fill, options = '') {
  return `<rect x="${x}" y="${y}" width="${width}" height="${height}" fill="${fill}" ${options}/>`;
}

function intervalLabel(data, [start, end]) {
  return `Chr ${data.chromosome}:${format(start + 1)}–${format(end)}`;
}

function drawTracks(data, event, view, summary) {
  const [start, end] = view;
  const [origin, geneEnd] = data.span;
  const clip = value => Math.max(start, Math.min(end, value));
  const x = value => LEFT + ((clip(value) - start) / (end - start)) * (RIGHT - LEFT);
  const modelsEnd = 62 + data.transcripts.length * ROW;
  const coverageEnd = modelsEnd + 94;
  const height = coverageEnd + sum(summary.groups.map(group => 40 + Math.max(group.length, 1) * ROW));
  const chartInk = '#243329';
  const grid = '#dce5d9';
  const muted = '#54675a';
  const modelColor = '#405747';
  const [targetStart, targetEnd] = event.interval.map(x);
  const ticks = axisTicks(start, end);
  const body = [rect(0, 0, WIDTH, height, '#fff')];
  if (targetEnd > targetStart) {
    body.push(rect(targetStart, TOP, targetEnd - targetStart, height - TOP, '#f7efd9'),
      line(targetStart, TOP, targetStart, height, '#cba451', 'stroke-dasharray="4 4"'),
      line(targetEnd, TOP, targetEnd, height, '#cba451', 'stroke-dasharray="4 4"'));
  }
  body.push(line(229, TOP, 229, height, grid), line(1099, TOP, 1099, height, grid),
    line(LEFT, TOP, RIGHT, TOP, '#819586'), text(18, 22, 'Genome position', 'font-weight="600"'),
    text(1165, 22, 'Reads', `fill="${muted}" text-anchor="end" font-weight="600"`));
  for (const tick of ticks) {
    const px = x(tick - 1);
    const anchor = px < LEFT + 24 ? 'start' : px > RIGHT - 24 ? 'end' : 'middle';
    body.push(line(px, TOP, px, height, grid), line(px, TOP - 4, px, TOP, '#819586'),
      text(px, 22, format(tick), `fill="${muted}" text-anchor="${anchor}"`));
  }
  body.push(text(18, 55, 'Gene models', 'font-weight="600"'));
  data.transcripts.forEach(({id, exons}, i) => {
    const y = 72 + i * ROW;
    body.push(text(18, y + 4, id, `fill="${muted}"`));
    for (const [exonIndex, [a, b]] of exons.entries()) {
      const previous = exons[exonIndex - 1];
      if (previous && x(a) > x(previous[1])) {
        const from = x(previous[1]);
        const to = x(a);
        body.push(line(from, y, to, y, modelColor));
        if (to - from > 17) {
          const middle = (from + to) / 2;
          const direction = data.strand === '-' ? -1 : 1;
          body.push(`<path d="M${middle - 2 * direction},${y - 3}l${4 * direction},3l${-4 * direction},3" fill="none" stroke="${modelColor}"/>`);
        }
      }
      if (x(b) > x(a)) body.push(rect(x(a), y - 6, x(b) - x(a), 12, modelColor, 'rx="1.5"'));
    }
  });
  body.push(line(0, modelsEnd, WIDTH, modelsEnd, grid), text(18, modelsEnd + 23, 'Read coverage', 'font-weight="600"'),
    text(18, modelsEnd + 42, 'Mean informative depth', `fill="${muted}"`));
  const binWidth = event.coverage_bin_width;
  const bins = event.coverage.map((alignedBases, i) => {
    const a = origin + i * binWidth;
    const b = Math.min(a + binWidth, geneEnd);
    return {a, b, depth: alignedBases / (b - a)};
  }).filter(({a, b}) => a < end && b > start);
  const maxDepth = Math.ceil(Math.max(0, ...bins.map(bin => bin.depth)));
  const baseline = coverageEnd - 12;
  body.push(line(LEFT, baseline, RIGHT, baseline, '#819586'),
    text(1165, baseline + 4, '0', `fill="${muted}" text-anchor="end"`));
  if (maxDepth) {
    const coverage = bins.map(({a, b, depth}) => `H${x(a)}V${baseline - depth * 61 / maxDepth}H${x(b)}`).join('');
    body.push(`<path d="M${LEFT},${baseline}${coverage}V${baseline}Z" fill="#93b29a" fill-opacity=".64" stroke="#688d73"/>`,
      text(1165, baseline - 57, format(maxDepth), `fill="${muted}" text-anchor="end"`));
  }
  let top = coverageEnd;
  CLASSES.forEach(({label, color}, groupIndex) => {
    const patterns = summary.groups[groupIndex];
    const total = summary.counts[groupIndex];
    const fraction = ratio(sum(patterns.map(pattern => pattern.count)), total);
    body.push(line(0, top, WIDTH, top, grid), rect(18, top + 12, 9, 9, color, 'rx="1.5"'),
      text(34, top + 21, label, `fill="${color}" font-weight="600" font-size="15"`),
      text(1165, top + 21, `${format(total)} total`, `fill="${color}" text-anchor="end" font-weight="600"`));
    if (fraction !== null && fraction < 1) {
      body.push(text(1165, top + 36, `${Math.floor(100 * fraction)}% shown`, `fill="${muted}" text-anchor="end" font-size="11"`));
    }
    if (!patterns.length) body.push(text(34, top + 47, 'No supporting reads', `fill="${muted}"`));
    patterns.forEach((pattern, i) => {
      const y = top + 47 + i * ROW;
      const details = `${label} pattern ${i + 1} · ${format(pattern.count)} reads · ${pattern.junctions.length / 2} splice junctions`;
      const [minStart, maxStart, minEnd, maxEnd] = pattern.endpoints.map(value => origin + value);
      const geometry = intervals(pattern.junctions, origin).map(([a, b]) => x(b) > x(a) ? line(x(a), y, x(b), y, color, 'stroke-width="1.5"') : '')
        .concat(intervals(pattern.blocks, origin).map(([a, b]) => x(b) > x(a) ? rect(x(a), y - 5, x(b) - x(a), 10, color, 'rx="1"') : ''));
      body.push(`<g class="ir-pattern" tabindex="0" role="group" aria-label="${escape(details)}"><title>${escape(`${details}\nAligned starts ${format(minStart + 1)}–${format(maxStart + 1)} · ends ${format(minEnd)}–${format(maxEnd)}`)}</title>${rect(4, y - 11, WIDTH - 8, 22, 'transparent', 'class="ir-row-focus" rx="3"')}${text(34, y + 4, `Pattern ${i + 1}`, `fill="${muted}"`)}${geometry.join('')}${text(1165, y + 4, format(pattern.count), 'text-anchor="end"')}</g>`);
    });
    top += 40 + Math.max(patterns.length, 1) * ROW;
  });
  return {height, body: `<g fill="${chartInk}" font-size="13" font-family="Geist, Arial, sans-serif">${body.join('')}</g>`};
}

function initialView(data, event) {
  const [start, end] = event.interval;
  const [minimum, maximum] = data.span;
  const width = Math.min(maximum - minimum, Math.max(1400, (end - start) * 3));
  const anchor = data.strand === '-' ? .64 : .36;
  const preferred = Math.round(((start + end) / 2 - width * anchor) / 100) * 100 - 1;
  const left = Math.max(minimum, Math.min(maximum - width, preferred));
  return [left, left + width];
}

function exportTracks(data, event, view, chart, summary) {
  const height = chart.height + 100;
  const sources = event.reconciled ? 'BAM counts match the catalogue sample counts' : 'BAM reanalysis · historical catalogue uses a separate count';
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${WIDTH}" height="${height}" viewBox="0 0 ${WIDTH} ${height}"><title>${escape(`IR evidence · ${event.id}`)}</title><metadata>${escape(`${event.uid} | ${data.release} | ${sources}`)}</metadata>${rect(0, 0, WIDTH, height, '#fff')}<g font-family="Arial, sans-serif" fill="#243329">${text(18, 28, `${event.id} · ${intervalLabel(data, event.interval)}`, 'font-size="20" font-weight="bold"')}${text(18, 49, `${data.release} · ${intervalLabel(data, view)} · ${sources}`, 'font-size="13"')}${text(18, 70, `IR ratio ${metric(summary.irRatio)} · IR specificity ${metric(summary.specificity)} · ${format(summary.informative)} informative reads · ${event.coverage_bin_width} bp coverage bins`, 'font-size="13"')}</g><g transform="translate(0 88)">${chart.body}</g></svg>`;
  const url = URL.createObjectURL(new Blob([svg], {type:'image/svg+xml;charset=utf-8'}));
  const link = document.createElement('a');
  link.href = url;
  link.download = `${event.id}.svg`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function renderViewer(host, data, params, release) {
  const event = data.events.find(item => item.uid === params.get('intron')) || data.events[0];
  const species = window.PLANTIR_RELEASES.species[release.species];
  const reference = `${release.reference_id} · ${release.annotation_id}`;
  const catalogueParams = new URLSearchParams({species:release.species, release:release.key});
  const speciesLink = `#catalogue?${escape(catalogueParams)}`;
  const published = event.published_counts;
  const publishedRetained = published[1] + published[2];
  const publishedInformative = sum(published);
  const releaseLink = `#release?${escape(new URLSearchParams({release:release.key}))}`;
  host.innerHTML = `
    <nav class="ir-breadcrumb" aria-label="Breadcrumb"><a href="#catalogue">Browse IR priors</a><span aria-hidden="true">›</span><a href="${speciesLink}"><i>${escape(species.name)}</i></a><span aria-hidden="true">›</span><span aria-current="page">${escape(data.gene)}</span></nav>
    <div class="ir-heading"><div><h1 id="ir-viewer-title">IR evidence viewer</h1><p><strong>${escape(data.gene)}</strong><span aria-hidden="true">/</span><i>${escape(species.name)}</i><span aria-hidden="true">/</span><a href="${releaseLink}">${escape(reference)}</a></p></div>
      <button type="button" class="button secondary" id="ir-export"><svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3v12m-4-4 4 4 4-4M5 16v4h14v-4"/></svg>Export SVG</button></div>
    <div class="ir-summary">
      <div class="ir-target"><div><label for="ir-target-select">Target intron</label><select id="ir-target-select">${data.events.map(item => `<option value="${escape(item.uid)}"${item === event ? ' selected' : ''}>${escape(item.id)}</option>`).join('')}</select></div>
        <div><span class="ir-label">Genomic interval</span><p class="ir-interval"><strong>${escape(intervalLabel(data, event.interval))}</strong><span>${escape(data.strand)} strand</span></p></div>
        <span class="ir-status${event.reconciled ? '' : ' ir-status-pilot'}">${event.reconciled ? 'High-confidence IR' : 'BAM reanalysis'}</span>
      </div>
      <dl class="ir-metrics" id="ir-metrics"></dl>
    </div>
    <section class="ir-panel" aria-labelledby="ir-tracks-title">
      <div class="ir-toolbar"><div><h2 id="ir-tracks-title">Read evidence</h2><p>Up to five structures per evidence class, ranked by read support</p></div>
        <div class="ir-zoom" role="group" aria-label="Zoom controls"><button type="button" data-zoom="out" aria-label="Zoom out">−</button><button type="button" data-zoom="in" aria-label="Zoom in">+</button><button type="button" data-zoom="reset">Reset</button></div></div>
      <div class="ir-region"><p id="ir-region" aria-live="polite"></p><span><i aria-hidden="true"></i>Selected IR interval</span></div>
      <div id="ir-plot" class="ir-plot" tabindex="0" role="region" aria-label="Genomic evidence tracks" aria-describedby="ir-keyboard"></div>
      <p id="ir-keyboard" class="sr-only">Use the left and right arrow keys to pan the genomic region. Use the zoom controls to change its scale.</p>
      <p class="ir-note"><strong>${event.reconciled ? 'Count verified.' : 'BAM reanalysis.'}</strong> ${event.reconciled ? 'The counts match the historical release sample by sample.' : `The viewer shows BAM reanalysis counts. The historical catalogue reports ${format(publishedInformative)} informative reads and IR specificity ${metric(ratio(published[1], publishedRetained))}.`} Coverage shows mean depth in ${event.coverage_bin_width} bp bins across informative reads.</p>
    </section>
    <div class="ir-legend"><strong>Evidence classes</strong>${CLASSES.map(({label, color}) => `<span><i style="background:${color}" aria-hidden="true"></i>${label}</span>`).join('')}<p>Retention-specific reads are a subset of retained reads.</p></div>`;

  const byId = id => host.querySelector(`#${id}`);
  const plot = byId('ir-plot');
  const summary = summarize(event);
  const details = [['IR ratio', metric(summary.irRatio)], ['IR specificity', metric(summary.specificity)],
    ['Informative reads', format(summary.informative)], ['Spliced reads', format(summary.counts[0])],
    ['Retained reads', format(summary.retained)], ['Retention-specific reads', format(summary.counts[1])]];
  byId('ir-metrics').innerHTML = details.map(([label, value]) => `<div><dt>${label}</dt><dd>${value}</dd></div>`).join('');
  const [minimum, maximum] = data.span;
  const initial = initialView(data, event);
  let view = initial;
  let chart;
  let drag;
  const minimumWidth = Math.min(80, maximum - minimum);
  const maximumWidth = maximum - minimum;

  function render() {
    const span = view[1] - view[0];
    const length = span >= 1000 ? `${Math.round(span / 100) / 10} kb` : `${format(span)} bp`;
    byId('ir-region').innerHTML = `Region <strong>${escape(intervalLabel(data, view))}</strong> <span aria-hidden="true">·</span> ${length}`;
    chart = drawTracks(data, event, view, summary);
    plot.innerHTML = `<svg viewBox="0 0 ${WIDTH} ${chart.height}" width="${WIDTH}" height="${chart.height}" role="group" aria-label="Gene models, read coverage and splice patterns">${chart.body}</svg>`;
    host.querySelector('[data-zoom="in"]').disabled = span <= minimumWidth;
    host.querySelector('[data-zoom="out"]').disabled = span >= maximumWidth;
  }

  function windowAt(start, width) {
    const bounded = Math.max(minimum, Math.min(maximum - width, Math.round(start)));
    if (view[0] === bounded && view[1] === bounded + width) return;
    view = [bounded, bounded + width];
    render();
  }

  byId('ir-target-select').addEventListener('change', change => {
    params.set('intron', change.target.value);
    location.hash = `catalogue?${params}`;
  });
  host.querySelector('.ir-zoom').addEventListener('click', click => {
    const action = click.target.dataset.zoom;
    if (action === 'reset') return windowAt(initial[0], initial[1] - initial[0]);
    if (!action) return;
    const span = view[1] - view[0];
    const width = Math.max(minimumWidth, Math.min(maximumWidth, Math.round(span * (action === 'in' ? .65 : 1.55))));
    windowAt(view[0] + (span - width) / 2, width);
  });
  plot.addEventListener('keydown', key => {
    if (key.key !== 'ArrowLeft' && key.key !== 'ArrowRight') return;
    key.preventDefault();
    const span = view[1] - view[0];
    if (key.target !== plot) plot.focus({preventScroll: true});
    windowAt(view[0] + (key.key === 'ArrowLeft' ? -.2 : .2) * span, span);
  });
  plot.addEventListener('pointerdown', pointer => {
    if (pointer.button !== 0 || !pointer.isPrimary) return;
    const bounds = plot.firstElementChild.getBoundingClientRect();
    const position = (pointer.clientX - bounds.left) * WIDTH / bounds.width;
    if (position < LEFT || position > RIGHT) return;
    drag = {id:pointer.pointerId, x:pointer.clientX, start:view[0], width:view[1] - view[0], scale:bounds.width * (RIGHT - LEFT) / WIDTH};
  });
  plot.addEventListener('pointermove', pointer => {
    if (drag?.id !== pointer.pointerId || Math.abs(pointer.clientX - drag.x) < 3) return;
    if (!plot.hasPointerCapture(pointer.pointerId)) plot.setPointerCapture(pointer.pointerId);
    windowAt(drag.start - (pointer.clientX - drag.x) * drag.width / drag.scale, drag.width);
  });
  for (const type of ['pointerup', 'pointercancel', 'pointerleave', 'lostpointercapture']) {
    plot.addEventListener(type, pointer => {
      if (drag?.id === pointer.pointerId && (type !== 'pointerleave' || !plot.hasPointerCapture(pointer.pointerId))) drag = undefined;
    });
  }
  byId('ir-export').addEventListener('click', () => exportTracks(data, event, view, chart, summary));
  render();
}

export async function openEvidence(host, params, isCurrent) {
  const release = window.PLANTIR_RELEASES.records[params.get('release')];
  const gene = params.get('evidence');
  const availability = window.PLANTIR_EVIDENCE?.[release?.key];
  const dataset = availability?.dataset;
  const events = availability?.[gene];
  const uid = params.get('intron');
  const legacyMatch = Array.isArray(events) && (!uid || events.includes(uid));
  const unavailable = () => {
    host.innerHTML = '<h1 id="ir-viewer-title">IR evidence viewer</h1><p role="status">Read structures are unavailable for this event and release.</p><a class="quiet-link" href="#catalogue">Return to Browse</a>';
  };
  if (!release || !gene || !/^[A-Za-z0-9_.-]+$/.test(gene) || (!dataset && !legacyMatch)) return unavailable();
  const namespace = release.key.split('/').map(encodeURIComponent).join('/');
  const base = dataset ? `${namespace}/${encodeURIComponent(dataset)}` : namespace;
  const response = await fetch(`data/ir-evidence/${base}/${encodeURIComponent(gene)}.json?v=2`);
  if (response.status === 404) {
    if (isCurrent()) unavailable();
    return;
  }
  if (!response.ok) throw new Error('Evidence file unavailable');
  const data = await response.json();
  if (data.schema !== 2 || data.release !== release.key || data.gene !== gene || !data.events.length) {
    throw new Error('Evidence file does not match the catalogue event');
  }
  if (uid && !data.events.some(event => event.uid === uid)) {
    if (isCurrent()) unavailable();
    return;
  }
  if (isCurrent()) renderViewer(host, data, params, release);
}
