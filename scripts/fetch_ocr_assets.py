"""Vendor pinned, self-hosted OCR assets. Never extract arbitrary tar paths."""
from base64 import b64encode
from hashlib import sha256, sha512
from pathlib import Path
import gzip
import io
import json
import tarfile
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1] / 'app/assets/ocr/6.0.1'
DATA_COMMIT = '87416418657359cb625c412a48b6e1d6d41c29bd'


def download(url):
    with urlopen(url, timeout=60) as response:
        return response.read()


def main():
    ROOT.mkdir(parents=True, exist_ok=True)
    packages = {}
    for package, version, members in [
        ('tesseract.js', '6.0.1', {
            'dist/tesseract.min.js': 'tesseract.min.js', 'dist/worker.min.js': 'worker.min.js',
            'LICENSE.md': 'LICENSE-tesseract.txt',
            'dist/tesseract.min.js.LICENSE.txt': 'tesseract.min.js.LICENSE.txt',
            'dist/worker.min.js.LICENSE.txt': 'worker.min.js.LICENSE.txt'}),
        ('tesseract.js-core', '6.0.0', {
            'tesseract-core-lstm.wasm.js': 'tesseract-core-lstm.wasm.js',
            'tesseract-core-simd-lstm.wasm.js': 'tesseract-core-simd-lstm.wasm.js',
            'tesseract-core-lstm.wasm': 'tesseract-core-lstm.wasm',
            'tesseract-core-simd-lstm.wasm': 'tesseract-core-simd-lstm.wasm',
            'LICENSE': 'LICENSE-core.txt'}),
    ]:
        meta = json.loads(download(f'https://registry.npmjs.org/{package}/{version}'))
        archive_data = download(meta['dist']['tarball'])
        expected = 'sha512-' + b64encode(sha512(archive_data).digest()).decode()
        if meta['dist']['integrity'] != expected:
            raise RuntimeError('Package integrity verification failed')
        with tarfile.open(fileobj=io.BytesIO(archive_data), mode='r:gz') as archive:
            for original, target in members.items():
                (ROOT / target).write_bytes(archive.extractfile('package/' + original).read())
        packages[package] = dict(version=version, integrity=expected, source=meta['dist']['tarball'])
    (ROOT / 'lang').mkdir(exist_ok=True)
    for language in ('kor', 'eng'):
        data = download(f'https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/{DATA_COMMIT}/{language}.traineddata')
        (ROOT / 'lang' / (language + '.traineddata.gz')).write_bytes(gzip.compress(data, mtime=0))
    (ROOT / 'LICENSE-tessdata.txt').write_bytes(download(
        f'https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/{DATA_COMMIT}/LICENSE'))
    metadata = dict(packages=packages, tessdata_fast_commit=DATA_COMMIT,
                    files={str(path.relative_to(ROOT)).replace('\\', '/'): sha256(path.read_bytes()).hexdigest()
                           for path in sorted(ROOT.rglob('*')) if path.is_file() and path.name != 'VENDOR.json'})
    (ROOT / 'VENDOR.json').write_text(json.dumps(metadata, indent=2) + '\n', encoding='utf-8')
    print('Pinned OCR assets verified and saved:', sum(path.stat().st_size for path in ROOT.rglob('*') if path.is_file()), 'bytes')


if __name__ == '__main__':
    main()
