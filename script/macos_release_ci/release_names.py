"""Choose the configured release filename using the final Mac app's actual architecture."""

from pathlib import Path
import tempfile

from contract import marketing_versions, validate_receipt
from package import app_identity, extract_zip, mount_image, native


def app_architecture(contents: Path, bundle_id: str, versions: tuple[str, ...]) -> str:
    _, executable = app_identity(contents, bundle_id, versions)
    result = native('/usr/bin/lipo', '-archs', str(executable), capture=True)
    architectures = result.stdout.decode('ascii').split()
    if len(architectures) == 2 and set(architectures) == {'arm64', 'x86_64'}:
        return 'universal'
    if len(architectures) == 1 and architectures[0] in {'arm64', 'x86_64'}:
        return architectures[0]
    raise ValueError('Unexpected Mach-O architecture in the final application.')


def release_name(package: Path, receipt: dict, config: dict) -> str:
    validate_receipt(receipt, config=config)
    extension = package.suffix.lower()
    if extension != Path(receipt['candidate_filename']).suffix:
        raise ValueError('The final package format does not match the receipt.')

    package = package.resolve(strict=True)
    tag = receipt['source_tag']
    versions = marketing_versions(tag)
    bundle_id = receipt['bundle_id']
    with tempfile.TemporaryDirectory(prefix='release-app-') as work:
        contents = Path(work) / 'contents'
        if extension == '.zip':
            extract_zip(package, contents)
            architecture = app_architecture(contents, bundle_id, versions)
        else:
            with mount_image(package, contents) as volume:
                architecture = app_architecture(volume, bundle_id, versions)

    filenames = config['bundles'][bundle_id][extension[1:]]
    if architecture not in filenames:
        raise ValueError(f'{bundle_id} does not have a configured {architecture} {extension[1:]} release.')
    return filenames[architecture].format(version=tag[1:], tag=tag)
