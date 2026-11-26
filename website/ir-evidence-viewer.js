const EVIDENCE_CLASSES = ['Spliced', 'Retention-specific', 'Other retained'];
const TRACKS = [
  { label: 'Spliced', color: '#42688e', classes: [0] },
  { label: 'Retained', color: '#397453', classes: [1, 2] },
];
const WIDTH = 1184;
const LEFT = 248;
const RIGHT = WIDTH - 18;
const TOP = 34;
const ROW = 26;
const format = new Intl.NumberFormat('en-US').format;
const escape = value => String(value).replace(/[&<>"']/g, char => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));

function publishedMetrics(row) {
  const fields = [
    ['IR ratio', 'IR_ratio'],
    ['IR specificity', 'IR_specificity'],
    ['Informative reads', 'N_informative'],
    ['Spliced reads', 'N_spliced'],
    ['Retained reads', 'N_retained'],
    ['Retention-specific reads', 'N_specific'],
  ];
  return fields.map(([label, key]) => {
    const raw = row[key];
    const value = Number(raw);
    if (raw == null || raw === '' || !Number.isFinite(value)) {
      throw new Error(`Published evidence is missing ${key}`);
    }
    return [label, key.startsWith('IR_') ? value.toFixed(3) : format(value)];
  });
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

function drawTracks(data, event, view) {
  const [start, end] = view;
  const [origin, geneEnd] = data.span;
  const clip = value => Math.max(start, Math.min(end, value));
  const x = value => LEFT + ((clip(value) - start) / (end - start)) * (RIGHT - LEFT);
  const modelsEnd = 62 + data.transcripts.length * ROW;
  const coverageEnd = modelsEnd + 94;
  const tracks = TRACKS.map(({label, color, classes}) => ({
    label, color,
    patterns: classes.flatMap(index => event.patterns[index].slice(0, 5)
      .map(pattern => ({pattern, evidenceClass: EVIDENCE_CLASSES[index]}))),
  }));
  const height = tracks.reduce((bottom, {patterns}) => bottom + 40 + Math.max(patterns.length, 1) * ROW, coverageEnd);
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
  body.push(line(229, TOP, 229, height, grid),
    line(LEFT, TOP, RIGHT, TOP, '#819586'), text(18, 22, 'Genome position', 'font-weight="600"'));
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
  body.push(line(LEFT, baseline, RIGHT, baseline, '#819586'));
  if (maxDepth) {
    const coverage = bins.map(({a, b, depth}) => `H${x(a)}V${baseline - depth * 61 / maxDepth}H${x(b)}`).join('');
    body.push(`<path d="M${LEFT},${baseline}${coverage}V${baseline}Z" fill="#93b29a" fill-opacity=".64" stroke="#688d73"/>`);
  }
  let top = coverageEnd;
  for (const {label, color, patterns} of tracks) {
    body.push(line(0, top, WIDTH, top, grid), rect(18, top + 12, 9, 9, color, 'rx="1.5"'),
      text(34, top + 21, label, `fill="${color}" font-weight="600" font-size="15"`));
    if (!patterns.length) body.push(text(34, top + 47, 'No supporting reads', `fill="${muted}"`));
    patterns.forEach(({pattern, evidenceClass}, i) => {
      const y = top + 47 + i * ROW;
      const geometry = intervals(pattern.junctions, origin).map(([a, b]) => x(b) > x(a) ? line(x(a), y, x(b), y, color, 'stroke-width="1.5"') : '')
        .concat(intervals(pattern.blocks, origin).map(([a, b]) => x(b) > x(a) ? rect(x(a), y - 5, x(b) - x(a), 10, color, 'rx="1"') : ''));
      const isSpecific = evidenceClass === EVIDENCE_CLASSES[1];
      const subtype = evidenceClass === label ? '' : `<g class="ir-pattern-subtype" aria-hidden="true">
        ${rect(106, y - 10, 116, 20, isSpecific ? '#edbbc8' : '#eff6ee', isSpecific ? 'rx="4" stroke="#d55c7a"' : 'rx="4" stroke="#9ab6a0"')}
        ${text(164, y + 4, evidenceClass, `text-anchor="middle" font-size="11"${isSpecific ? ' fill="#161213"' : ''}`)}
      </g>`;
      body.push(`<g class="ir-pattern" tabindex="0" role="group" aria-label="${escape(`${evidenceClass} pattern ${i + 1}`)}">
        ${rect(4, y - 11, WIDTH - 8, 22, 'transparent', 'class="ir-row-focus" rx="3"')}
        ${text(34, y + 4, `Pattern ${i + 1}`, `fill="${muted}"`)}${geometry.join('')}${subtype}
      </g>`);
    });
    top += 40 + Math.max(patterns.length, 1) * ROW;
  }
  const subtypeStyle = `<style>
    .ir-pattern-subtype { visibility: hidden; pointer-events: none; }
    .ir-pattern:hover .ir-pattern-subtype, .ir-pattern:focus .ir-pattern-subtype { visibility: visible; }
  </style>`;
  return {height, body: `${subtypeStyle}<g fill="${chartInk}" font-size="13" font-family="Geist, Arial, sans-serif">${body.join('')}</g>`};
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

function exportTracks(data, event, view, chart, metrics) {
  const chartOffset = 122;
  const height = chart.height + chartOffset;
  const [headline, counts] = [metrics.slice(0, 3), metrics.slice(3)]
    .map(group => group.map(([label, value]) => `${label} ${value}`).join(' · '));
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${WIDTH}" height="${height}" viewBox="0 0 ${WIDTH} ${height}">
    <title>${escape(`IR evidence · ${event.id}`)}</title>
    <metadata>${escape(`${event.uid} | ${data.release} | Published IR metrics | BAM read tracks`)}</metadata>
    ${rect(0, 0, WIDTH, height, '#fff')}
    <g font-family="Arial, sans-serif" fill="#243329" font-size="13">
      ${text(18, 28, `${event.id} · ${intervalLabel(data, event.interval)}`, 'font-size="20" font-weight="bold"')}
      ${text(18, 49, `${data.release} · ${intervalLabel(data, view)}`)}
      ${text(18, 70, `Published IR evidence · ${headline}`)}
      ${text(18, 89, counts)}
      ${text(18, 108, `BAM read tracks · ${event.coverage_bin_width} bp coverage bins`)}
    </g>
    <g transform="translate(0 ${chartOffset})">${chart.body}</g>
  </svg>`;
  const url = URL.createObjectURL(new Blob([svg], {type:'image/svg+xml;charset=utf-8'}));
  const link = document.createElement('a');
  link.href = url;
  link.download = `${event.id}.svg`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function renderViewer(host, data, params, release, event, metrics) {
  const species = window.PLANTIR_RELEASES.species[release.species];
  const reference = `${release.reference_id} · ${release.annotation_id}`;
  const catalogueParams = new URLSearchParams({species:release.species, release:release.key});
  const speciesLink = `#catalogue?${escape(catalogueParams)}`;
  const releaseLink = `#release?${escape(new URLSearchParams({release:release.key}))}`;
  host.innerHTML = `
    <nav class="ir-breadcrumb" aria-label="Breadcrumb"><a href="#catalogue">Browse IR priors</a><span aria-hidden="true">›</span><a href="${speciesLink}"><i>${escape(species.name)}</i></a><span aria-hidden="true">›</span><span aria-current="page">${escape(data.gene)}</span></nav>
    <div class="ir-heading"><div><h1 id="ir-viewer-title">IR evidence viewer</h1><p><strong>${escape(data.gene)}</strong><span aria-hidden="true">/</span><i>${escape(species.name)}</i><span aria-hidden="true">/</span><a href="${releaseLink}">${escape(reference)}</a></p></div>
      <button type="button" class="button secondary" id="ir-export"><svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3v12m-4-4 4 4 4-4M5 16v4h14v-4"/></svg>Export SVG</button></div>
    <div class="ir-summary">
      <div class="ir-target"><div><label for="ir-target-select">Target intron</label><select id="ir-target-select">${data.events.map(item => `<option value="${escape(item.uid)}"${item === event ? ' selected' : ''}>${escape(item.id)}</option>`).join('')}</select></div>
        <div><span class="ir-label">Genomic interval</span><p class="ir-interval"><strong>${escape(intervalLabel(data, event.interval))}</strong><span>${escape(data.strand)} strand</span></p></div>
        <span class="ir-status">Published IR evidence</span>
      </div>
      <dl class="ir-metrics" id="ir-metrics"></dl>
    </div>
    <section class="ir-panel" aria-labelledby="ir-tracks-title">
      <div class="ir-toolbar"><div><h2 id="ir-tracks-title">BAM read tracks</h2><p>Up to five structures per retained subtype. Hover, focus, or tap a retained row to see its subtype.</p></div>
        <div class="ir-zoom" role="group" aria-label="Zoom controls"><button type="button" data-zoom="out" aria-label="Zoom out">−</button><button type="button" data-zoom="in" aria-label="Zoom in">+</button><button type="button" data-zoom="reset">Reset</button></div></div>
      <div class="ir-region"><p id="ir-region" aria-live="polite"></p><span><i aria-hidden="true"></i>Selected IR interval</span></div>
      <div id="ir-plot" class="ir-plot" tabindex="0" role="region" aria-label="Genomic evidence tracks" aria-describedby="ir-keyboard"></div>
      <p id="ir-keyboard" class="sr-only">Use the left and right arrow keys to pan the genomic region. Use the zoom controls to change its scale.</p>
      <p class="ir-note">Coverage shows mean depth of informative BAM reads in ${event.coverage_bin_width} bp bins.</p>
    </section>
    <div class="ir-legend"><strong>Evidence classes</strong>${TRACKS.map(({label, color}) => `<span><i style="background:${color}" aria-hidden="true"></i>${label}</span>`).join('')}<p>Retention-specific reads are a subset of retained reads.</p></div>`;

  const byId = id => host.querySelector(`#${id}`);
  const plot = byId('ir-plot');
  byId('ir-metrics').innerHTML = metrics.map(([label, value]) => `<div><dt>${label}</dt><dd>${value}</dd></div>`).join('');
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
    chart = drawTracks(data, event, view);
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
  plot.addEventListener('click', click => {
    click.target.closest('.ir-pattern')?.focus({preventScroll: true});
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
  byId('ir-export').addEventListener('click', () => exportTracks(data, event, view, chart, metrics));
  render();
}

export async function openEvidence(host, params, isCurrent, loadStudyData) {
  const release = window.PLANTIR_RELEASES.records[params.get('release')];
  const gene = params.get('evidence');
  const availability = window.PLANTIR_EVIDENCE?.[release?.key];
  const events = availability?.[gene];
  const uid = params.get('intron');
  const legacyMatch = Array.isArray(events) && (!uid || events.includes(uid));
  const unavailable = () => {
    host.innerHTML = '<h1 id="ir-viewer-title">IR evidence viewer</h1><p role="status">Read structures are unavailable for this event and release.</p><a class="quiet-link" href="#catalogue">Return to Browse</a>';
  };
  if (!release || !gene || !/^[A-Za-z0-9_.-]+$/.test(gene) || (availability?.complete !== true && !legacyMatch)) return unavailable();
  const namespace = release.key.split('/').map(encodeURIComponent).join('/');
  const response = await fetch(`data/ir-evidence/${namespace}/${encodeURIComponent(gene)}.json`, {cache: 'no-cache'});
  if (response.status === 404) {
    if (isCurrent()) unavailable();
    return;
  }
  if (!response.ok) throw new Error('Evidence file unavailable');
  const data = await response.json();
  if (data.schema !== 2 || data.release !== release.key || data.gene !== gene || !data.events.length) {
    throw new Error('Evidence file does not match the catalogue event');
  }
  const event = uid ? data.events.find(item => item.uid === uid) : data.events[0];
  if (!event) {
    if (isCurrent()) unavailable();
    return;
  }
  if (!isCurrent()) return;
  const view = window.PlantIRReleases.selection(params);
  const {events: catalogue} = await loadStudyData(view);
  if (!isCurrent()) return;
  const uidColumn = catalogue.columns.indexOf('intron_uid');
  const geneColumn = catalogue.columns.indexOf('gene_id');
  const row = catalogue.rows.find(values => values[uidColumn] === event.uid && values[geneColumn] === gene);
  if (!row) throw new Error('Evidence event is missing from the selected release catalogue');
  const published = Object.fromEntries(catalogue.columns.map((column, i) => [column, row[i]]));
  renderViewer(host, data, params, release, event, publishedMetrics(published));
}
