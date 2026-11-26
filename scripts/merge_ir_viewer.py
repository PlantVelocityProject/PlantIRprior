"""Build release-specific website tracks from the archived per-sample evidence."""

from contextlib import closing
import csv
import gzip
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import zlib

from artifact_lifecycle import directory_lock
from discovery_io import atomic_write
from download_reads import child_path, sha256
from website_release import read_csv, safe_path, verified_file


INDEX_PREFIX = 'window.PLANTIR_EVIDENCE = '
CLASSES = ['spliced', 'retention_specific', 'other_retained']


def sync_viewers(website, releases, archive, references, cache):
    root = safe_path(website, 'data/ir-evidence')
    if archive.is_symlink():
        raise ValueError(f'Symlinked IR viewer archive: {archive}')
    if not root.exists() and not any(child_path(archive, Path(r['key']).parent).exists() for r in releases):
        return
    root.mkdir(parents=True, exist_ok=True)

    def deliver(*, merge):
        index_path = child_path(root, 'index.js')
        index = {}
        if index_path.exists():
            script = index_path.read_text().strip()
            if not script.startswith(INDEX_PREFIX) or not script.endswith(';'):
                raise ValueError(f'Invalid IR viewer index: {index_path}')
            index = json.loads(script[len(INDEX_PREFIX):-1])
            if not isinstance(index, dict):
                raise ValueError(f'Invalid IR viewer index: {index_path}')
        updated = dict(index)
        for release in releases:
            key = release['key']
            namespace = Path(key).parent
            folder = child_path(archive, namespace)
            destination = child_path(root, key)
            enabled = folder.exists() or destination.parent.exists() or any(
                Path(entry).parent == namespace for entry in index)
            if not enabled:
                continue
            _, events = read_csv(safe_path(website, release['files']['events']['path']))
            if not complete_viewer(destination, release, events, cache):
                if not merge:
                    return False
                try:
                    merge_release(website, destination, folder, references, release, events)
                except (sqlite3.Error, EOFError, zlib.error) as exc:
                    raise ValueError(f'IR viewer merge failed for {key}: {exc}') from exc
            updated[key] = {'complete': True}
        if updated != index:
            body = INDEX_PREFIX + json.dumps(updated, ensure_ascii=False, separators=(',', ':')) + ';\n'
            atomic_write(index_path, body.encode(), mode=0o644)
        return True

    with directory_lock(root):
        if deliver(merge=False):
            return
    if not archive.is_dir():
        raise ValueError(f'IR viewer sample archive is missing: {archive}')
    # Keep the same lock order used by the BAM exporter.
    with directory_lock(archive, shared=True), directory_lock(root):
        deliver(merge=True)


def complete_viewer(destination, release, events, cache):
    try:
        manifest = json.loads(child_path(destination, 'manifest.json').read_bytes())
        expected = {row['gene_id'] for row in events}
        files = manifest['files']
        if (manifest['release'] != release['key'] or manifest['cohort_hash'] != release['cohort_hash']
                or manifest['reference_sha256'] != release['reference_sha256']
                or manifest['catalogue_sha256'] != release['files']['events']['sha256']
                or manifest['events'] != release['events'] or manifest['genes'] != len(expected)
                or not isinstance(files, dict) or files.keys() != expected):
            return False
        for gene, digest in files.items():
            verified_file(child_path(destination, f'{gene}.json'), digest, cache)
    except (OSError, ValueError, KeyError, TypeError):
        return False
    return True


def verify_archive_file(path, receipt):
    if path.stat().st_size != receipt['bytes'] or sha256(path) != receipt['sha256']:
        raise ValueError(f'IR viewer archive checksum mismatch: {path}')


def bind_sample(receipt, source):
    if ('evidence_sha256' in receipt and receipt['evidence_sha256'] != source['sha256']
            or 'evidence_report_sha256' in receipt and receipt['evidence_report_sha256'] != source.get('report_sha256')):
        raise ValueError('archive belongs to a different formal evidence version')
    # Older managed receipts can still be linked through the formal run report.
    if 'evidence_report_sha256' not in receipt and source.get('report_sha256') is not None:
        path = Path(source['path'] + '.run.json')
        if not path.is_file() or sha256(path) != source['report_sha256']:
            raise ValueError('formal evidence report is unavailable or has changed')
        provenance = json.loads(path.read_bytes())['agent']['provenance']
        if (not provenance.get('alignment_fingerprint')
                or receipt.get('alignment_fingerprint') != provenance['alignment_fingerprint']
                or receipt.get('input_sha256') != {
                    name: entry['sha256'] for name, entry in provenance['inputs'].items()}):
            raise ValueError('archived alignment does not match the formal evidence report')


def spool_sample(db, folder, accession, receipt, layout, uids, targets):
    samples = child_path(folder, 'samples')
    if (receipt['accession'] != accession or
            not isinstance(receipt['identity'], dict) or
            any(receipt['identity'].get(key) != value for key, value in layout.items()) or
            json.loads(child_path(samples, f'{accession}.run.json').read_bytes()) != receipt):
        raise ValueError('sample receipt differs from the archive manifest or reference')
    path = child_path(samples, f'{accession}.jsonl.gz')
    verify_archive_file(path, receipt)
    missing = informative = 0

    def selected_rows(stream):
        nonlocal missing, informative
        for uid, body in zip(uids, stream, strict=True):
            row = json.loads(body)
            if not isinstance(row, dict) or row.get('intron_uid') != uid:
                raise ValueError(f'archive intron order differs from catalogue at {uid}')
            if row.get('status') == 'missing_contig':
                missing += 1
                continue
            if 'status' in row:
                raise ValueError(f'Unrecognized archive row status at {uid}')
            if any(row['totals']):
                informative += 1
                if uid in targets:
                    yield targets[uid], body
            elif uid in targets and (row['totals'] != [0, 0, 0]
                                     or row['patterns'] != [[], [], []] or row['coverage'] != []):
                raise ValueError(f'Invalid empty IR viewer archive row at {uid}')

    with gzip.open(path, 'rb') as stream, db:
        db.executemany('INSERT INTO tracks VALUES (?, ?)', selected_rows(stream))
        if (receipt['missing_contig_introns'] != missing or receipt['analyzed_introns'] != len(uids) - missing
                or receipt['informative_introns'] != informative):
            raise ValueError('sample row counts differ from archive receipt')


def merge_release(website, destination, folder, references, release, events):
    # Load the scientific runtime only when a release actually needs building.
    from export_ir_viewer import (BINS, TOP, PARAMETERS, ReleasePlan, json_bytes,
                                  read_genes, replace_release, validate_segment, write_release)
    from export_ir_sample_tracks import bin_width

    key = release['key']
    namespace = Path(key).parent
    manifest_path = child_path(folder, 'manifest.json')
    if not manifest_path.is_file():
        raise ValueError(f'Missing IR viewer sample archive for {key}: {manifest_path}')
    manifest = json.loads(manifest_path.read_bytes())
    layout = dict(schema_version=1, namespace=namespace.as_posix(), coordinate_system='0-based-half-open',
                  classes=CLASSES, max_coverage_bins=BINS, parameters=PARAMETERS,
                  reference_sha256=release['reference_sha256'])
    if (not isinstance(manifest, dict) or not isinstance(manifest.get('files'), dict)
            or any(manifest.get(k) != v for k, v in layout.items())):
        raise ValueError(f'Incompatible IR viewer sample archive for {key}')
    source = json.loads(safe_path(website, release['files']['provenance']['path']).read_bytes())
    cohort = {entry['accession']: entry['source'] for entry in source['samples']}
    if len(cohort) != release['samples'] or len(events) != release['events']:
        raise ValueError(f'IR viewer cohort or event count differs from {key}')
    missing = sorted(cohort.keys() - manifest['files'].keys())
    if missing:
        raise ValueError(f'{key}: IR viewer archives missing for {len(missing)} release samples '
                         f'({", ".join(missing[:10])})')
    gtf = child_path(references, namespace / 'genes.gtf')
    if sha256(gtf) != release['reference_sha256']['annotation']:
        raise ValueError(f'GTF digest differs from published release {key}')
    catalogue = child_path(folder, 'introns.tsv.gz')
    verify_archive_file(catalogue, manifest['intron_catalogue'])
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='.evidence-merge-', dir=destination.parent) as temporary:
        work = Path(temporary)
        genes = read_genes(gtf, events, work)
        targets = {}
        for gene in genes:
            for intron in gene.targets:
                targets[intron.intron_uid] = (
                    gene.identifier, intron.intron_id, gene.chrom, gene.strand,
                    *(str(value) for value in (intron.start0, intron.end0, *gene.span, bin_width(gene))))
        uids = []
        with gzip.open(catalogue, 'rt', encoding='utf-8', newline='') as stream:
            reader = csv.reader(stream, delimiter='\t')
            if next(reader, []) != ['intron_uid', 'gene_id', 'intron_id', 'chromosome', 'strand',
                                    'start0', 'end0', 'gene_start0', 'gene_end0', 'coverage_bin_width']:
                raise ValueError(f'Invalid IR viewer intron catalogue header for {key}')
            for uid, *geometry in reader:
                if uid in targets and targets[uid] != tuple(geometry):
                    raise ValueError(f'IR viewer annotation geometry differs for {uid}')
                uids.append(uid)
        positions = {uid: position for position, uid in enumerate(uids)}
        if len(positions) != len(uids) or len(uids) != manifest['annotated_introns'] or targets.keys() - positions.keys():
            raise ValueError(f'Incomplete or duplicate IR viewer intron catalogue for {key}')
        selected = {uid: positions[uid] for uid in targets}
        samples = []
        with closing(sqlite3.connect(work / 'tracks.sqlite3')) as db:
            db.execute('CREATE TABLE tracks (event INTEGER NOT NULL, body BLOB NOT NULL)')
            for accession, formal_source in sorted(cohort.items()):
                receipt = manifest['files'][validate_segment(accession)]
                try:
                    bind_sample(receipt, formal_source)
                    spool_sample(db, folder, accession, receipt, layout, uids, selected)
                except (OSError, ValueError, KeyError, TypeError, EOFError, zlib.error) as exc:
                    raise ValueError(f'{key}: invalid IR viewer archive for {accession}: {exc}') from exc
                samples.append(dict(accession=accession, sha256=receipt['sha256'], identity=receipt['identity'],
                                    evidence_sha256=formal_source['sha256'],
                                    evidence_report_sha256=formal_source.get('report_sha256')))
            db.execute('CREATE INDEX tracks_event ON tracks (event)')
            for gene in genes:
                summary = []
                for intron in gene.targets:
                    rows = db.execute('SELECT body FROM tracks WHERE event = ? ORDER BY rowid',
                                      (selected[intron.intron_uid],))
                    summary.append(merge_event(gene, intron, rows, bin_width(gene)))
                data = dict(schema=2, release=key, gene=gene.identifier, chromosome=gene.chrom, strand=gene.strand,
                            coordinate_system=layout['coordinate_system'], span=gene.span, transcripts=gene.transcripts,
                            sample_count=len(cohort), events=summary)
                (work / f'{gene.identifier}.json').write_bytes(json_bytes(data))
        identity = dict(release=key, cohort_hash=release['cohort_hash'], reference_sha256=release['reference_sha256'],
                        catalogue_sha256=release['files']['events']['sha256'], parameters=PARAMETERS,
                        source='sample_archives', archive_catalogue=manifest['intron_catalogue'],
                        merger_sha256=sha256(Path(__file__)), top_patterns=TOP, coverage_bins=BINS, samples=samples)
        stage = work / 'release'
        stage.mkdir(mode=0o755)
        write_release(ReleasePlan(release, samples, genes, {}, identity, work), stage)
        replace_release(stage, destination)


def merge_event(gene, intron, rows, width):
    from export_ir_viewer import Alignment, Coverage, EventTotals, Pattern

    origin, end = gene.span
    coverage = Coverage(origin, end, width)
    totals = EventTotals(coverage, matched_samples=False)
    for (body,) in rows:
        row = json.loads(body)
        depths = row['coverage']
        if len(depths) != len(coverage.edges) or any(type(depth) is not int or depth < 0 for depth in depths):
            raise ValueError(f'Invalid archived coverage for {intron.intron_uid}')
        for i, depth in enumerate(depths):
            coverage.edges[i] += depth
        if len(row['totals']) != len(CLASSES) or len(row['patterns']) != len(CLASSES):
            raise ValueError(f'Invalid archived evidence classes for {intron.intron_uid}')
        for category, (count, patterns) in enumerate(zip(row['totals'], row['patterns'], strict=True)):
            group = totals.patterns[category]
            if (type(count) is not int or count < 0 or
                    count != sum(pattern['count'] for pattern in patterns)):
                raise ValueError(f'Invalid archived pattern support for {intron.intron_uid}')
            totals.counts[category] += count
            for pattern in patterns:
                blocks = absolute_intervals(pattern['blocks'], origin)
                junctions = absolute_intervals(pattern['junctions'], origin)
                endpoints = [position + origin for position in pattern['endpoints']]
                if (not blocks or len(endpoints) != 4 or type(pattern['count']) is not int or
                        pattern['count'] <= 0 or not endpoints[0] <= blocks[0][0] <= endpoints[1] or
                        not endpoints[2] <= blocks[-1][1] <= endpoints[3]):
                    raise ValueError(f'Invalid archived read pattern for {intron.intron_uid}')
                alignment = Alignment(blocks[0][0], blocks[-1][1], blocks, junctions)
                previous = group.get(junctions)
                if previous is None:
                    group[junctions] = Pattern(alignment, endpoints, pattern['count'])
                    continue
                previous.count += pattern['count']
                previous.endpoints[:] = [combine(old, new) for combine, old, new in
                                         zip((min, max, min, max), previous.endpoints, endpoints, strict=True)]
                if alignment.rank() < previous.representative.rank():
                    previous.representative = alignment
    return totals.encode(intron, gene)


def absolute_intervals(offsets, origin):
    if any(type(offset) is not int for offset in offsets):
        raise ValueError('Invalid coordinate in archived read pattern')
    intervals = tuple((start + origin, end + origin)
                      for start, end in zip(offsets[::2], offsets[1::2], strict=True))
    if any(start < 0 or end <= start for start, end in intervals):
        raise ValueError('Invalid interval in archived read pattern')
    return intervals
