#!/usr/bin/env python3
"""Export static PlantIRPrior evidence tracks from a release cohort's indexed BAMs."""

import argparse
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass, field
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
from tempfile import TemporaryDirectory

import pysam
from plantvelo import irprior

from artifact_lifecycle import directory_lock
from discovery_io import atomic_write, digest, sync_directory
from website_release import refresh_asset_versions

SPECIES = ('ath', 'gmx', 'osa', 'sly', 'zma')
BAM_DIRECTORIES = {
    'Iso-seq': '22.iso_seq',
    'ONT PCR-cDNA-seq': '21.ont_pcr_cdna',
    'ONT cDNA-seq': '21.ont_pcr_cdna',
    'ONT direct RNA-seq': '23.ont_direct_rna',
    'FLEP-seq': '24.flep_seq',
    'FLEP-seq2': '24.flep_seq',
}
PARAMETERS = dict(min_mapq=20, min_anchor=8, min_intron_coverage=0.90,
                  splice_tolerance=5, strand_mode='unstranded')
CLASSIFY = {key: PARAMETERS[key] for key in ('min_anchor', 'min_intron_coverage', 'splice_tolerance')}
TOP = 5
BINS = 256
SAFE_SEGMENT = re.compile(r'[A-Za-z0-9_.-]+\Z')


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, separators=(',', ':')) + '\n').encode()


def csv_rows(path):
    with path.open(encoding='utf-8-sig', newline='') as handle:
        return list(csv.DictReader(handle))


def file_hash(path):
    checksum = hashlib.sha256()
    with path.open('rb') as handle:
        for block in iter(lambda: handle.read(1 << 20), b''):
            checksum.update(block)
    return checksum.hexdigest()


def validate_segment(value):
    if not SAFE_SEGMENT.fullmatch(value) or value in ('.', '..'):
        raise ValueError(f'Invalid release path segment: {value!r}')
    return value


def flatten(intervals, origin):
    return [position - origin for interval in intervals for position in interval]


def coalesce(blocks):
    merged = []
    for start, end in blocks:
        if merged and merged[-1][1] == start:
            merged[-1] = (merged[-1][0], end)
        else:
            merged.append((start, end))
    return tuple(merged)


@dataclass(frozen=True, slots=True)
class Alignment:
    start: int
    end: int
    blocks: tuple
    junctions: tuple

    def rank(self):
        return (-sum(end - start for start, end in self.blocks), self.blocks, self.junctions)


class EventReads:
    """Apply the counter's per-sample read name rules before tallying patterns."""

    def __init__(self):
        self.spliced = {}
        self.retained = {}

    def record(self, name, category, alignment):
        records = self.spliced if category == 0 else self.retained
        previous = records.get(name)
        if previous is None or category < previous[0] or (
            category == previous[0] and alignment.rank() < previous[1].rank()
        ):
            records[name] = (category, alignment)

    def final(self):
        yield from (value for key, value in self.spliced.items() if key not in self.retained)
        yield from (value for key, value in self.retained.items() if key not in self.spliced)


@dataclass(slots=True)
class Pattern:
    representative: Alignment
    endpoints: list
    count: int = 1

    @classmethod
    def create(cls, alignment):
        return cls(alignment, [alignment.start, alignment.start, alignment.end, alignment.end])

    def add(self, alignment):
        self.count += 1
        lo_start, hi_start, lo_end, hi_end = self.endpoints
        self.endpoints[:] = [min(lo_start, alignment.start), max(hi_start, alignment.start),
                             min(lo_end, alignment.end), max(hi_end, alignment.end)]
        if alignment.rank() < self.representative.rank():
            self.representative = alignment

    def encode(self, origin):
        return dict(blocks=flatten(self.representative.blocks, origin),
                    junctions=flatten(self.representative.junctions, origin),
                    endpoints=[position - origin for position in self.endpoints], count=self.count)


class Coverage:
    """Sum aligned bases per bin using a difference array for interior bins."""

    def __init__(self, start, end, width):
        self.start = start
        self.end = end
        self.width = width
        size = (end - start + width - 1) // width
        self.edges = [0] * size
        self.deltas = [0] * size

    def add(self, blocks):
        origin, end, width = self.start, self.end, self.width
        edges, deltas = self.edges, self.deltas
        for start, stop in blocks:
            start = max(start, origin) - origin
            stop = min(stop, end) - origin
            if start >= stop:
                continue
            first = start // width
            last = (stop - 1) // width
            if first == last:
                edges[first] += stop - start
            else:
                edges[first] += (first + 1) * width - start
                edges[last] += stop - last * width
                deltas[first + 1] += width
                deltas[last] -= width

    def values(self):
        whole = 0
        result = []
        for edge, delta in zip(self.edges, self.deltas, strict=True):
            whole += delta
            result.append(edge + whole)
        return result


@dataclass
class Gene:
    identifier: str
    chrom: str
    strand: str
    span: tuple
    transcripts: list
    introns: list
    targets: list
    published: dict


@dataclass
class EventTotals:
    coverage: Coverage
    patterns: list = field(default_factory=lambda: [{}, {}, {}])
    counts: list = field(default_factory=lambda: [0, 0, 0])
    matched_samples: bool = True

    def add_sample(self, reads, expected):
        counts = [0, 0, 0]
        for category, alignment in reads.final():
            counts[category] += 1
            group = self.patterns[category]
            pattern = group.get(alignment.junctions)
            if pattern is None:
                group[alignment.junctions] = Pattern.create(alignment)
            else:
                pattern.add(alignment)
            self.coverage.add(alignment.blocks)
        for category, count in enumerate(counts):
            self.counts[category] += count
        self.matched_samples &= tuple(counts) == expected

    def encode(self, intron, gene):
        patterns = []
        for group in self.patterns:
            ranked = sorted(group.items(), key=lambda entry: (-entry[1].count, entry[0]))[:TOP]
            patterns.append([pattern.encode(gene.span[0]) for _, pattern in ranked])
        published = gene.published[intron.intron_uid]
        return dict(uid=intron.intron_uid, id=intron.intron_id, interval=[intron.start0, intron.end0],
                    totals=self.counts, patterns=patterns, coverage=self.coverage.values(),
                    coverage_bin_width=self.coverage.width, published_counts=published,
                    reconciled=self.matched_samples and self.counts == published)


def read_genes(gtf, catalogue, cache):
    selected = defaultdict(dict)
    for entry in catalogue:
        gene = validate_segment(entry['gene_id'])
        uid = entry['intron_uid']
        retained, specific, spliced = (int(entry[key]) for key in ('N_retained', 'N_specific', 'N_spliced'))
        if uid in selected[gene] or not 0 <= specific <= retained or spliced < 0:
            raise ValueError(f'Invalid or duplicate catalogue event {uid}')
        selected[gene][uid] = [spliced, specific, retained - specific]
    transcripts = defaultdict(lambda: defaultdict(set))
    with TemporaryDirectory(dir=cache) as temporary:
        subset = Path(temporary) / 'targets.gtf'
        with gtf.open('rb') as source, subset.open('wb') as target:
            for line in source:
                if b'\texon\t' not in line:
                    continue
                fields = line.split(b'\t', 8)
                if len(fields) != 9 or fields[2] != b'exon':
                    continue
                gene_match = re.search(rb'(?:^|;\s*)gene_id\s+"([^"]+)"', fields[8])
                if not gene_match or (identifier := gene_match[1].decode()) not in selected:
                    continue
                attrs = irprior.parse_gtf_attributes(fields[8].decode())
                target.write(line)
                transcripts[identifier][attrs['transcript_id']].add((int(fields[3]) - 1, int(fields[4])))
        introns = defaultdict(list)
        for intron in irprior.load_introns_from_gtf(subset):
            introns[intron.gene_id].append(intron)
    genes = []
    for identifier, published in selected.items():
        models = introns[identifier]
        targets = [intron for intron in models if intron.intron_uid in published]
        if {intron.intron_uid for intron in targets} != published.keys():
            raise ValueError(f'Catalogue and GTF intron UIDs differ for {identifier}')
        chrom, strand = targets[0].chrom, targets[0].strand
        if any((intron.chrom, intron.strand) != (chrom, strand) for intron in models):
            raise ValueError(f'Ambiguous reference location for {identifier}')
        tx = [dict(id=name, exons=sorted(exons)) for name, exons in sorted(transcripts[identifier].items())]
        span = (min(a for model in tx for a, _ in model['exons']), max(b for model in tx for _, b in model['exons']))
        genes.append(Gene(identifier, chrom, strand, span, tx, models, targets, published))
    return sorted(genes, key=lambda gene: (gene.chrom, gene.span, gene.identifier))


def bam_inputs(root, species, cohort):
    directory = root if species == 'ath' else root / species
    candidates = defaultdict(list)
    for path in directory.glob('2[1-4].*/*/genome.sorted.bam'):
        candidates[path.parent.name].append(path)
    samples = []
    for sample, protocol in sorted(cohort.items()):
        paths = candidates[sample]
        if len(paths) > 1:
            paths = [path for path in paths if path.parent.parent.name == BAM_DIRECTORIES.get(protocol)]
        if len(paths) != 1:
            raise ValueError(f'{species}/{sample}: expected one BAM for {protocol}, found {len(paths)}')
        bam = paths[0]
        index = next((path for path in (bam.with_suffix('.bam.bai'), bam.with_suffix('.bai'),
                                       bam.with_suffix('.bam.csi'), bam.with_suffix('.csi')) if path.is_file()), None)
        if index is None:
            raise ValueError(f'{species}/{sample}: BAM index unavailable')
        samples.append((sample, bam.resolve(), index.resolve()))
    return samples


def compare_file(path, byte_uids, expected_sha256):
    result = {}
    checksum = hashlib.sha256()
    with path.open('rb') as handle:
        header = handle.readline()
        checksum.update(header)
        columns = header.rstrip().split(b'\t')
        uid_column, spliced, specific, retained = (columns.index(key) for key in (
            b'intron_uid', b'N_spliced', b'N_specific', b'N_retained'))
        for line in handle:
            checksum.update(line)
            uid = line.split(b'\t', uid_column + 1)[uid_column]
            if uid in byte_uids:
                fields = line.split(b'\t', max(uid_column, spliced, specific, retained) + 1)
                if uid.decode() in result:
                    raise ValueError(f'Duplicate historical event in {path.name}: {uid.decode()}')
                n_specific = int(fields[specific])
                result[uid.decode()] = (int(fields[spliced]), n_specific, int(fields[retained]) - n_specific)
    if checksum.hexdigest() != expected_sha256:
        raise ValueError(f'Historical evidence digest differs from published cohort: {path.name}')
    return result


def sample_signature(paths):
    return [dict(name=path.name, bytes=path.stat().st_size, mtime_ns=path.stat().st_mtime_ns)
            for path in paths]


def collect_sample(bam, gene, totals, expected=None):
    # The counter fetches each intron with a 50 bp flank and deduplicates by name.
    intervals = [(target, max(0, target.start0 - 50), target.end0 + 50) for target in gene.targets]
    read_sets = {target.intron_uid: EventReads() for target in gene.targets}
    start = min(start for _, start, _ in intervals)
    end = max(end for _, _, end in intervals)
    for read in bam.fetch(gene.chrom, start, end):
        if not irprior.pass_read_filter(read, PARAMETERS['min_mapq']):
            continue
        active = [target for target, start, end in intervals if irprior.read_reference_span_overlaps(read, start, end)]
        if not active:
            continue
        evidence = irprior.get_read_evidence(read)
        blocks = coalesce(evidence.blocks)
        evidence.blocks = blocks
        alignment = None
        statuses = {target.intron_id: irprior.classify_read_for_intron(read, target, evidence=evidence, **CLASSIFY)
                    for target in active}
        for target in active:
            status = statuses[target.intron_id]
            if status not in ('retained', 'spliced'):
                continue
            if alignment is None:
                alignment = Alignment(blocks[0][0], blocks[-1][1], blocks, tuple(evidence.splice_intervals))
            if status == 'spliced':
                category = 0
            else:
                specific = irprior.retained_read_is_specific(read, target, gene.introns, evidence=evidence,
                                                            _statuses=statuses, **CLASSIFY)
                category = 1 if specific else 2
            read_sets[target.intron_uid].record(read.query_name, category, alignment)
    for uid, reads in read_sets.items():
        totals[uid].add_sample(reads, expected.get(uid) if expected is not None else None)


def build_group(genes, samples, historical, release, destination):
    totals = {}
    for gene in genes:
        start, end = gene.span
        width = max(1, (end - start + BINS - 1) // BINS)
        totals[gene.identifier] = {target.intron_uid: EventTotals(Coverage(start, end, width)) for target in gene.targets}
    for sample, bam_path, index in samples:
        expected = historical.get(sample, {})
        with pysam.AlignmentFile(bam_path, 'rb', index_filename=str(index), require_index=True) as bam:
            contigs = dict(zip(bam.references, bam.lengths, strict=True))
            for gene in genes:
                if gene.chrom not in contigs:
                    # A release reference can have organellar contigs omitted in some BAMs.
                    for target in gene.targets:
                        totals[gene.identifier][target.intron_uid].matched_samples = False
                    continue
                if gene.span[1] > contigs[gene.chrom]:
                    raise ValueError(f'{sample}: {gene.identifier} outside BAM reference bounds')
                collect_sample(bam, gene, totals[gene.identifier], expected)
    for gene in genes:
        evidence = totals[gene.identifier]
        data = dict(schema=2, release=release, gene=gene.identifier, chromosome=gene.chrom, strand=gene.strand,
                    coordinate_system='0-based-half-open', span=gene.span, transcripts=gene.transcripts,
                    sample_count=len(samples), events=[evidence[i.intron_uid].encode(i, gene) for i in gene.targets])
        atomic_write(destination / f'{gene.identifier}.json', json_bytes(data), mode=0o644)
    return len(genes)


@dataclass
class ReleasePlan:
    release: dict
    samples: list
    genes: list
    historical: dict
    receipt: dict
    destination: Path


def prepare(args, release, stage):
    release_key = release['key']
    key = Path(*(validate_segment(part) for part in release_key.split('/')))
    if len(key.parts) != 4 or key.parts[0] != release['species']:
        raise ValueError(f'Invalid release key: {release_key}')
    reference = args.references / Path(*key.parts[:3])
    gtf = reference / 'genes.gtf'
    if file_hash(gtf) != release['reference_sha256']['annotation']:
        raise ValueError(f'GTF digest differs from published release {release_key}')
    for label in ('events', 'samples', 'provenance'):
        entry = release['files'][label]
        if file_hash(args.website / entry['path']) != entry['sha256']:
            raise ValueError(f'{label} digest differs from published release {release_key}')
    catalogue = csv_rows(args.website / release['files']['events']['path'])
    rows = csv_rows(args.website / release['files']['samples']['path'])
    cohort = {entry['Accession']: entry.get('Protocol', '') for entry in rows}
    if len(catalogue) != release['events'] or len(rows) != release['samples'] or len(cohort) != len(rows):
        raise ValueError(f'Cohort or event count disagrees with {release_key}')
    samples = bam_inputs(args.bam_root, release['species'], cohort)
    identity = dict(release=release_key, cohort_hash=release['cohort_hash'], reference_sha256=release['reference_sha256'],
                    catalogue_sha256=release['files']['events']['sha256'], parameters=PARAMETERS,
                    exporter_sha256=file_hash(Path(__file__)), classifier_sha256=file_hash(Path(irprior.__file__)),
                    pysam=pysam.__version__, top_patterns=TOP, coverage_bins=BINS,
                    samples=[dict(accession=sample, alignment_directory=bam.parent.parent.name,
                                  files=sample_signature((bam, index))) for sample, bam, index in samples])
    historical = {}
    if args.historical:
        provenance = json.loads((args.website / release['files']['provenance']['path']).read_text())
        hashes = {entry['accession']: entry['source']['sha256'] for entry in provenance['samples']}
        byte_uids = {entry['intron_uid'].encode() for entry in catalogue}
        legacy_dir = args.historical / Path(*key.parts[:3])
        for sample in sorted(cohort):
            path = legacy_dir / f'{sample}.intron_prior.tsv'
            if path.is_file() and sample in hashes:
                historical[sample] = compare_file(path, byte_uids, hashes[sample])
        verified = len(historical)
        print(f'{release["species"]}: verified {verified}/{len(samples)} historical sample TSV digests', flush=True)
    identity['historical_samples_verified'] = sorted(historical)
    mode = 'historical' if args.historical else 'bam-only'
    work = stage / 'release-checkpoints' / key / mode
    inputs = work / 'inputs.json'
    if work.exists() and (not inputs.is_file() or inputs.read_bytes() != json_bytes(identity)):
        shutil.rmtree(work)
    out = work / 'genes'
    out.mkdir(parents=True, exist_ok=True)
    if not inputs.exists():
        atomic_write(inputs, json_bytes(identity))
    genes = read_genes(gtf, catalogue, work)
    print(f'{release["species"]}: {len(genes):,} genes, {len(catalogue):,} events, {len(samples)} indexed BAMs', flush=True)
    return ReleasePlan(release, samples, genes, historical, identity, out)


def groups_for(plan, group_size):
    pending = [gene for gene in plan.genes if not (plan.destination / f'{gene.identifier}.json').is_file()]
    groups = []
    for gene in pending:
        weight = sum(sum(counts) for counts in gene.published.values())
        if weight >= 500_000:
            groups.append([gene])
    remainder = [gene for gene in pending if sum(sum(counts) for counts in gene.published.values()) < 500_000]
    return groups + [remainder[i:i + group_size] for i in range(0, len(remainder), group_size)]


def replace_release(stage, namespace):
    previous = namespace.with_name(f'.{namespace.name}.previous')
    if previous.exists():
        if namespace.exists():
            shutil.rmtree(previous)
        else:
            previous.rename(namespace)
    if namespace.exists():
        namespace.rename(previous)
    try:
        stage.rename(namespace)
    except BaseException:
        if previous.exists():
            previous.rename(namespace)
        raise
    sync_directory(namespace.parent)
    if previous.exists():
        shutil.rmtree(previous)
        sync_directory(namespace.parent)


def install(plan, root):
    namespace = root / plan.release['key']
    namespace.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='.evidence-', dir=namespace.parent) as tmp:
        stage = Path(tmp) / 'release'
        stage.mkdir(mode=0o755)
        receipt = write_release(plan, stage)
        replace_release(stage, namespace)
    print(f'{plan.release["species"]}: installed {receipt["genes"]:,} genes and {receipt["events"]:,} events, '
          f'{receipt["bytes"] / 1_000_000:.1f} MB, {receipt["reconciled_events"]:,} events matched sample counts', flush=True)


def write_release(plan, namespace):
    key = plan.release['key']
    files = {}
    events = 0
    reconciled = 0
    size = 0
    for gene in plan.genes:
        filename = f'{gene.identifier}.json'
        body = (plan.destination / filename).read_bytes()
        data = json.loads(body)
        actual = {event['uid'] for event in data['events']}
        if data['schema'] != 2 or data['release'] != key or data['gene'] != gene.identifier or actual != gene.published.keys():
            raise ValueError(f'Invalid checkpoint for {key}/{filename}')
        for event in data['events']:
            if (len(event['totals']) != 3 or len(event['patterns']) != 3 or not 1 <= len(event['coverage']) <= BINS
                or any(sum(pattern['count'] for pattern in patterns) > total or len(patterns) > TOP
                       for total, patterns in zip(event['totals'], event['patterns'], strict=True))):
                raise ValueError(f'Invalid evidence totals for {event["uid"]}')
        events += len(actual)
        reconciled += sum(event['reconciled'] for event in data['events'])
        size += len(body)
        files[gene.identifier] = digest(body)
        atomic_write(namespace / filename, body, mode=0o644)
    if events != plan.release['events']:
        raise ValueError(f'Incomplete event coverage for {key}')
    receipt = dict(plan.receipt, genes=len(files), events=events, reconciled_events=reconciled, bytes=size, files=files)
    atomic_write(namespace / 'manifest.json', json_bytes(receipt), mode=0o644)
    return receipt


def load_index(path):
    if not path.exists():
        return {}
    prefix = 'window.PLANTIR_EVIDENCE = '
    script = path.read_text().strip()
    if not script.startswith(prefix) or not script.endswith(';'):
        raise ValueError(f'Unrecognized evidence availability index: {path}')
    return json.loads(script[len(prefix):-1])


def write_index(path, index):
    atomic_write(path, b'window.PLANTIR_EVIDENCE = ' + json_bytes(index).rstrip() + b';\n', mode=0o644)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bam-root', required=True, type=Path)
    parser.add_argument('--references', type=Path, default=Path('storage/references'))
    parser.add_argument('--historical', type=Path, help='Validate and compare historic single-sample TSVs from this evidence root')
    parser.add_argument('--website', type=Path, default=Path('website'))
    parser.add_argument('--checkpoints', type=Path, default=Path('storage/ir-viewer-export'))
    parser.add_argument('--species', nargs='+', choices=SPECIES, default=SPECIES)
    parser.add_argument('--workers', type=int, default=8)
    parser.add_argument('--group-size', type=int, default=24)
    args = parser.parse_args()
    if args.workers < 1 or args.group_size < 1:
        parser.error('--workers and --group-size must be positive')
    args.checkpoints.mkdir(parents=True, exist_ok=True)
    root = args.website / 'data/ir-evidence'
    root.mkdir(parents=True, exist_ok=True)
    with directory_lock(args.checkpoints), directory_lock(root):
        releases = json.loads((args.website / 'data/releases/index.json').read_text())
        index_path = root / 'index.js'
        index = load_index(index_path)
        for species in dict.fromkeys(args.species):
            release = releases['records'][releases['latest'][species]]
            plan = prepare(args, release, args.checkpoints)
            groups = groups_for(plan, args.group_size)
            done = len(plan.genes) - sum(map(len, groups))
            print(f'{species}: resuming at {done:,}/{len(plan.genes):,} genes', flush=True)
            if groups:
                with ProcessPoolExecutor(max_workers=args.workers) as pool:
                    pending = {}
                    for group in groups:
                        uids = [target.intron_uid for gene in group for target in gene.targets]
                        historical = {sample: {uid: counts[uid] for uid in uids if uid in counts}
                                      for sample, counts in plan.historical.items()}
                        future = pool.submit(build_group, group, plan.samples, historical, release['key'], plan.destination)
                        pending[future] = group
                    for future in as_completed(pending):
                        done += future.result()
                        print(f'{species}: {done:,}/{len(plan.genes):,} genes exported', flush=True)
            install(plan, root)
            index[release['key']] = {'complete': True}
            write_index(index_path, index)
            refresh_asset_versions(args.website)
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (ValueError, OSError, RuntimeError) as error:
        sys.exit(str(error))
