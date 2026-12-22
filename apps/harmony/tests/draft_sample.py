"""Exact-length offline test fixture. No script or publication step."""
import hashlib
import io
import json
import re
import zipfile


LIMIT = 30 * 1024 * 1024


def digest(data):
    return hashlib.sha256(data).hexdigest()


def sample(version, size):
    """Deterministic, non-executable ZIP of exactly the requested number of bytes."""
    assert re.fullmatch(r'[6-8]\d{3}(\.[6-8]\d{3}){2}', version)
    assert size in {LIMIT, LIMIT+1}
    # All offsets and member sizes fit in ZIP32. JSON sizes will have eight digits for this file.
    chunk = b'ERP2 disposable lab. No code.\n'
    page = b'<!doctype html><title>Disposable test only</title>'
    pad = size - 1000
    for _ in range(2):
        parts = [('index.html', page), ('assets/sample.txt', (chunk * (pad//len(chunk)+1))[:pad])]
        manifest = dict(version=version, minNative=1, api=2, server='',
                        files=[dict(path=k, sha256=digest(v), size=len(v)) for k,v in parts])
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer,'w') as z:
            z.writestr(zipfile.ZipInfo('bundle.json'),json.dumps(manifest, sort_keys=True).encode())
            for key, data in parts:
                z.writestr(zipfile.ZipInfo(key), data)
        result=buffer.getvalue()
        if len(result)==size:
            return result, dict(version=version, size=size, sha256=digest(result), textBytes=pad+len(page))
        pad+=size-len(result)
    raise RuntimeError('Draft archive length did not converge')
