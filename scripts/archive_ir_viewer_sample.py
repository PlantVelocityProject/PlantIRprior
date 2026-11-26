"""Archive one registered BAM for the IR viewer under the caller's directory locks."""

import json
from pathlib import Path
import re
import signal
import sys

from discovery_io import atomic_write, sync_directory
from download_reads import child_path
from export_ir_sample_tracks import (BINS, PARAMETERS, evidence_rows, fasta_identity, file_hash,
                                     intron_catalogue, irprior, json_bytes, load_genes, pysam,
                                     source_identity, validate_segment, write_gzip)


def archive_sample(request):
    root = Path(request['output'])
    namespace = request['namespace']
    parts = [validate_segment(part) for part in namespace.split('/')]
    accession = request['accession']
    if len(parts) != 3 or not re.fullmatch(r'(?:SRR|ERR|DRR|CRR)\d+', accession):
        raise ValueError('Invalid IR viewer namespace or accession')
    folder = child_path(root, Path(*parts))
    samples = child_path(folder, 'samples')
    manifest_path = child_path(folder, 'manifest.json')
    catalogue = child_path(folder, 'introns.tsv.gz')
    destination = child_path(samples, f'{accession}.jsonl.gz')
    report = child_path(samples, f'{accession}.run.json')
    bam, index = map(Path, request['paths'])
    references = request['references']
    hashes = {name: entry['sha256'] for name, entry in references.items()}
    layout = dict(schema_version=1, namespace=namespace, reference_sha256=hashes,
                  coordinate_system='0-based-half-open', parameters=PARAMETERS,
                  classes=['spliced', 'retention_specific', 'other_retained'], max_coverage_bins=BINS)
    identity = dict(layout, classifier_sha256=file_hash(Path(irprior.__file__)), pysam=pysam.__version__,
                    exporter_sha256=file_hash(Path(__file__).with_name('export_ir_sample_tracks.py')),
                    track_code_sha256=file_hash(Path(__file__).with_name('export_ir_viewer.py')))
    binding = dict(alignment_fingerprint=request['alignment_fingerprint'],
                   input_sha256=request['input_sha256'])
    manifest = json.loads(manifest_path.read_bytes()) if manifest_path.exists() else None
    if manifest is not None:
        if any(manifest.get(key) != value for key, value in layout.items()):
            raise ValueError('Existing IR viewer archive uses an incompatible reference or track format')
        if catalogue.stat().st_size != manifest['intron_catalogue']['bytes'] or file_hash(catalogue) != manifest['intron_catalogue']['sha256']:
            raise ValueError('Existing IR viewer intron catalogue failed verification')
    try:
        existing = json.loads(report.read_bytes()) if report.is_file() else {}
    except ValueError:
        existing = {}
    reusable = (isinstance(existing, dict) and all(existing.get(key) == value for key, value in binding.items())
                and existing.get('accession') == accession and existing.get('identity') == identity
                and destination.is_file() and destination.stat().st_size == existing.get('bytes')
                and file_hash(destination) == existing.get('sha256'))
    if reusable and manifest is not None:
        receipt = existing
    else:
        gtf = Path(references['annotation']['path'])
        genome, lengths = fasta_identity(Path(references['genome']['path']))
        if genome != hashes['genome'] or file_hash(gtf) != hashes['annotation']:
            raise ValueError('IR viewer reference changed before extraction')
        genes = load_genes(gtf)
        introns = sum(len(gene.introns) for gene in genes)
        folder.mkdir(parents=True, exist_ok=True)
        if manifest is None:
            catalogue_entry = write_gzip(catalogue, intron_catalogue(genes))
            manifest = dict(identity, status='complete', annotated_introns=introns,
                            catalogue_samples=0, indexed_samples=0, completed_samples=0,
                            missing_indexed_bam=[], intron_catalogue=catalogue_entry, files={}, errors={})
        elif manifest['annotated_introns'] != introns:
            raise ValueError('IR viewer intron count disagrees with the existing catalogue')
        if reusable:
            receipt = existing
        else:
            source = source_identity(bam, index)
            for path in (bam, index):
                if file_hash(path) != binding['input_sha256'][path.name]:
                    raise ValueError(f'IR viewer input differs from its alignment receipt: {path.name}')
            samples.mkdir(exist_ok=True)
            counts = dict(analyzed_introns=0, informative_introns=0, missing_contig_introns=0)
            with pysam.AlignmentFile(bam, 'rb', index_filename=str(index), require_index=True) as alignment:
                output = write_gzip(destination, evidence_rows(alignment, genes, lengths, counts))
            if source_identity(bam, index) != source:
                raise ValueError('BAM or index changed during IR viewer extraction')
            receipt = dict(accession=accession, source=source, identity=identity, **binding, **counts, **output)
    if receipt['analyzed_introns'] + receipt['missing_contig_introns'] != manifest['annotated_introns']:
        raise ValueError('IR viewer sample did not cover the complete intron catalogue')
    if not reusable and file_hash(destination) != receipt['sha256']:
        raise ValueError('IR viewer sample failed checksum verification')
    evidence = {key: request[key] for key in ('evidence_sha256', 'evidence_report_sha256')}
    if not reusable or any(receipt.get(key) != value for key, value in evidence.items()):
        receipt.update(evidence)
        atomic_write(report, json_bytes(receipt))
    manifest['files'][accession] = receipt
    manifest['errors'].pop(accession, None)
    manifest['missing_indexed_bam'] = [item for item in manifest['missing_indexed_bam'] if item != accession]
    complete = len(manifest['files'])
    manifest.update(completed_samples=complete, indexed_samples=max(manifest['indexed_samples'], complete),
                    catalogue_samples=max(manifest['catalogue_samples'], complete + len(manifest['missing_indexed_bam'])))
    atomic_write(manifest_path, json_bytes(manifest))
    for directory in (folder, folder.parent, folder.parent.parent, root, root.parent):
        sync_directory(directory)
    return {'status': 'reused' if reusable else 'archived', 'sha256': receipt['sha256']}


def interrupted(_signum, _frame):
    raise RuntimeError('IR viewer archive interrupted')


if __name__ == '__main__':
    signal.signal(signal.SIGINT, interrupted)
    signal.signal(signal.SIGTERM, interrupted)
    try:
        if len(sys.argv) != 3 or sys.argv[1] != 'archive':
            raise ValueError('Expected an IR viewer archive request')
        print(json.dumps(archive_sample(json.loads(sys.argv[2]))))
    except (OSError, ValueError, KeyError, TypeError, RuntimeError) as error:
        sys.exit(str(error))
