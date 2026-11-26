#!/usr/bin/env python3
"""Archive complete per-sample IR read tracks for reference-annotated introns."""

import argparse
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
import csv
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from tempfile import NamedTemporaryFile

from artifact_lifecycle import directory_lock
from discovery_io import atomic_write, sync_directory
from export_ir_viewer import (BAM_DIRECTORIES, BINS, PARAMETERS, SPECIES, Coverage, EventTotals,
                             Gene, collect_sample, file_hash, irprior, json_bytes, pysam,
                             validate_segment)


def write_gzip(path, rows):
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent, suffix='.partial', delete=False) as raw:
            temporary = Path(raw.name)
            with gzip.GzipFile(filename='', mode='wb', compresslevel=1, fileobj=raw, mtime=0) as compressed:
                compressed.writelines(rows)
            raw.flush()
            os.fsync(raw.fileno())
        checksum = file_hash(temporary)
        size = temporary.stat().st_size
        temporary.replace(path)
        sync_directory(path.parent)
        return {'sha256': checksum, 'bytes': size}
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def load_genes(gtf):
    models = defaultdict(list)
    for intron in irprior.load_introns_from_gtf(gtf):
        models[intron.gene_id].append(intron)
    spans = {}
    with gtf.open() as stream:
        for line in stream:
            columns = line.rstrip('\n').split('\t', 8)
            if len(columns) != 9 or columns[2] != 'exon':
                continue
            key = irprior.parse_gtf_attributes(columns[8]).get('gene_id')
            if key not in models:
                continue
            start, end = int(columns[3]) - 1, int(columns[4])
            left, right = spans.get(key, (start, end))
            spans[key] = (min(start, left), max(end, right))
    genes = []
    for key, introns in models.items():
        locations = {(intron.chrom, intron.strand) for intron in introns}
        if len(locations) != 1:
            raise ValueError(f'Ambiguous reference location for {key}')
        chrom, strand = locations.pop()
        genes.append(Gene(key, chrom, strand, spans[key], [], introns, introns, {}))
    if not genes:
        raise ValueError(f'No annotated introns: {gtf}')
    return sorted(genes, key=lambda gene: (gene.chrom, gene.span, gene.identifier))


def fasta_identity(path):
    """Return physical reference hash and sequence lengths with one streaming read."""
    checksum = hashlib.sha256()
    lengths = {}
    name = None
    with path.open('rb') as stream:
        for line in stream:
            checksum.update(line)
            if line.startswith(b'>'):
                name = line[1:].split()[0].decode()
                if name in lengths:
                    raise ValueError(f'Duplicate FASTA sequence {name}')
                lengths[name] = 0
            elif name:
                lengths[name] += len(line.strip())
    return checksum.hexdigest(), lengths


def bin_width(gene):
    return max(1, (gene.span[1] - gene.span[0] + BINS - 1) // BINS)


def intron_catalogue(genes):
    yield b'intron_uid\tgene_id\tintron_id\tchromosome\tstrand\tstart0\tend0\tgene_start0\tgene_end0\tcoverage_bin_width\n'
    for gene in genes:
        width = bin_width(gene)
        for intron in gene.introns:
            row = (intron.intron_uid, gene.identifier, intron.intron_id, gene.chrom, gene.strand,
                   intron.start0, intron.end0, *gene.span, width)
            yield ('\t'.join(map(str, row)) + '\n').encode()


def find_inputs(legacy, managed, catalogue):
    candidates = defaultdict(list)
    for path in sorted(legacy.glob('2[1-4].*/*/genome.sorted.bam')):
        candidates[path.parent.name].append(path)
    for path in sorted(managed.glob('*/genome.sorted.bam')):
        candidates[path.parent.name].append(path)
    for row in catalogue:
        accession = row['Accession']
        if not re.fullmatch(r'(?:SRR|ERR|DRR|CRR)\d+', accession):
            raise ValueError(f'Invalid sample accession {accession}')
        pairs = []
        for bam in candidates[accession]:
            indexes = (bam.with_suffix('.bam.bai'), bam.with_suffix('.bai'),
                       bam.with_suffix('.bam.csi'), bam.with_suffix('.csi'))
            index = next((path for path in indexes if path.is_file()), None)
            if index is not None:
                pairs.append((bam, index))
        if len(pairs) > 1:
            directory = BAM_DIRECTORIES.get(row.get('Protocol'))
            pairs = [pair for pair in pairs if pair[0].parent.parent.name == directory]
            if len(pairs) != 1:
                raise ValueError(f'Ambiguous indexed BAM for {accession}')
        yield accession, pairs[0] if pairs else None


def source_identity(bam, index):
    result = {}
    for name, path in [('bam', bam), ('index', index)]:
        stat = path.stat()
        result[name] = dict(path=str(path.resolve()), bytes=stat.st_size, mtime_ns=stat.st_mtime_ns)
    return result


def evidence_rows(bam, genes, reference_lengths, counts):
    contigs = dict(zip(bam.references, bam.lengths, strict=True))
    if not contigs or any(reference_lengths.get(name) != length for name, length in contigs.items()):
        raise ValueError('BAM sequence names or lengths differ from the registered genome')
    if bam.header.to_dict().get('HD', {}).get('SO') not in ('coordinate', 'unknown', None):
        raise ValueError('BAM header indicates a non-coordinate sort order')
    bam.check_index()
    for gene in genes:
        start, end = gene.span
        if gene.chrom not in reference_lengths or end > reference_lengths[gene.chrom]:
            raise ValueError(f'Annotation outside reference bounds: {gene.identifier}')
        if gene.chrom not in contigs:
            for intron in gene.introns:
                counts['missing_contig_introns'] += 1
                yield json_bytes({'intron_uid': intron.intron_uid, 'status': 'missing_contig'})
            continue
        width = bin_width(gene)
        totals = {intron.intron_uid: EventTotals(Coverage(start, end, width)) for intron in gene.introns}
        collect_sample(bam, gene, totals)
        for uid, event in totals.items():
            counts['analyzed_introns'] += 1
            if not any(event.counts):
                # The reference catalogue gives bin geometry. Empty arrays encode zero depth.
                yield json_bytes(dict(intron_uid=uid, totals=[0, 0, 0], patterns=[[], [], []], coverage=[]))
                continue
            counts['informative_introns'] += 1
            groups = [[group[key].encode(start) for key in sorted(group)] for group in event.patterns]
            yield json_bytes(dict(intron_uid=uid, totals=event.counts, patterns=groups, coverage=event.coverage.values()))


def initialize_worker(genes, lengths):
    global reference_genes, reference_lengths
    reference_genes, reference_lengths = genes, lengths


def export_sample(accession, paths, identity, folder):
    bam, index = paths
    destination = folder / f'{accession}.jsonl.gz'
    report = folder / f'{accession}.run.json'
    source = source_identity(bam, index)
    counts = dict(analyzed_introns=0, informative_introns=0, missing_contig_introns=0)
    with pysam.AlignmentFile(bam, 'rb', index_filename=str(index), require_index=True) as alignment:
        output = write_gzip(destination, evidence_rows(alignment, reference_genes, reference_lengths, counts))
    if source != source_identity(bam, index):
        destination.unlink()
        raise ValueError(f'BAM or index changed while extracting {accession}')
    result = {'accession': accession, 'source': source, 'identity': identity, **counts, **output}
    atomic_write(report, json_bytes(result))
    return result


def reuse_sample(accession, paths, identity, folder):
    data = folder / f'{accession}.jsonl.gz'
    report = folder / f'{accession}.run.json'
    if not data.is_file() or not report.is_file():
        return None
    try:
        record = json.loads(report.read_bytes())
        if (record['accession'] == accession and record['identity'] == identity
                and (paths is None or record['source'] == source_identity(*paths))
                and record['bytes'] == data.stat().st_size
                and record['sha256'] == file_hash(data)):
            return record
    except (ValueError, KeyError):
        pass
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bam-root', type=Path, required=True)
    parser.add_argument('--references', type=Path, default=Path('storage/references'))
    parser.add_argument('--alignment-dir', type=Path, default=Path('storage/alignments'))
    parser.add_argument('--samples', type=Path, default=Path('metadata/samples_info.tsv'))
    parser.add_argument('--release-index', type=Path, default=Path('website/data/releases/index.json'))
    parser.add_argument('--output', type=Path, default=Path('storage/ir-viewer-export'))
    parser.add_argument('--species', nargs='+', choices=SPECIES, default=SPECIES)
    parser.add_argument('--workers', type=int, default=12)
    args = parser.parse_args()
    if args.workers < 1:
        parser.error('--workers must be positive')
    index = json.loads(args.release_index.read_bytes())
    with args.samples.open(newline='') as stream:
        catalogue = list(csv.DictReader(stream, delimiter='\t'))
    args.output.mkdir(parents=True, exist_ok=True)
    failed = False
    with directory_lock(args.output):
        for species in dict.fromkeys(args.species):
            release = index['records'][index['latest'][species]]
            key = Path(species, validate_segment(release['reference_id']), validate_segment(release['annotation_id']))
            rows = [row for row in catalogue if row['Species'].replace('_', ' ') == index['species'][species]['name']]
            legacy = args.bam_root if species == 'ath' else args.bam_root / species
            inputs = dict(find_inputs(legacy, args.alignment_dir / key, rows))
            if len(inputs) != len(rows):
                raise ValueError(f'Duplicate catalogue accession for {key}')
            reference = args.references / key
            gtf = reference / 'genes.gtf'
            metadata = json.loads((reference / 'reference.json').read_bytes())
            genome, lengths = fasta_identity(reference / 'genome.fa')
            hashes = {'genome': genome, 'annotation': file_hash(gtf)}
            if any(value != metadata['files'][name]['sha256'] for name, value in hashes.items()):
                raise ValueError(f'Registered reference digest mismatch for {key}')
            genes = load_genes(gtf)
            folder = args.output / key
            samples = folder / 'samples'
            samples.mkdir(parents=True, exist_ok=True)
            identity = dict(schema_version=1, namespace=key.as_posix(), reference_sha256=hashes,
                            classifier_sha256=file_hash(Path(irprior.__file__)), pysam=pysam.__version__,
                            exporter_sha256=file_hash(Path(__file__)),
                            track_code_sha256=file_hash(Path(__file__).with_name('export_ir_viewer.py')),
                            coordinate_system='0-based-half-open', parameters=PARAMETERS,
                            classes=['spliced', 'retention_specific', 'other_retained'], max_coverage_bins=BINS)
            shared = write_gzip(folder / 'introns.tsv.gz', intron_catalogue(genes))
            introns = sum(len(gene.introns) for gene in genes)
            available = {a: p for a, p in inputs.items() if p is not None}
            files = {}
            errors = {}
            missing = []

            def save(status):
                manifest = dict(**identity, status=status, annotated_introns=introns, catalogue_samples=len(rows),
                                indexed_samples=len(available), completed_samples=len(files), missing_indexed_bam=missing,
                                intron_catalogue=shared, files=dict(sorted(files.items())), errors=errors)
                atomic_write(folder / 'manifest.json', json_bytes(manifest))

            pending = {}
            for accession, paths in inputs.items():
                record = reuse_sample(accession, paths, identity, samples)
                if record is not None:
                    files[accession] = record
                elif paths is None:
                    missing.append(accession)
                else:
                    pending[accession] = paths
            missing.sort()
            print(f'{key}: {introns:,} introns, {len(available)} indexed BAMs, {len(missing)} missing, '
                  f'reused {len(files)}', flush=True)
            save('running')
            if pending:
                with ProcessPoolExecutor(max_workers=args.workers, initializer=initialize_worker,
                                         initargs=(genes, lengths)) as pool:
                    ordered = sorted(pending.items(), key=lambda item: item[1][0].stat().st_size)
                    futures = {pool.submit(export_sample, a, p, identity, samples): a for a, p in ordered}
                    for future in as_completed(futures):
                        accession = futures[future]
                        try:
                            files[accession] = future.result()
                            print(f'{key} {accession}: {len(files)}/{len(available)} sample files complete', flush=True)
                        except (OSError, ValueError, RuntimeError) as error:
                            errors[accession] = str(error)
                            print(f'{key} {accession}: {error}', file=sys.stderr, flush=True)
                        save('running')
            save('partial' if errors else 'complete')
            failed |= bool(errors)
    return int(failed)


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, ValueError, RuntimeError) as error:
        sys.exit(str(error))
