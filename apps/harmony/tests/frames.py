"""Measure luminance in existing lab screenshots. No screenshot pixels are saved in the report."""
import argparse
import hashlib
import json
from pathlib import Path

from PIL import Image


def brightness(path):
    with Image.open(path) as frame:
        width, height = frame.size
        # Exclude status, nav bar and the native tabs. Sample at most ~70k points.
        pixels = frame.load()
        count = dark = ink = 0
        for y in range(height // 12, height * 7 // 8, max(1, height // 300)):
            for x in range(width // 32, width * 31 // 32, max(1, width // 180)):
                rgb = pixels[x, y][:3]
                count += 1
                if max(rgb) < 16:
                    dark += 1
                if min(rgb) < 180:
                    ink += 1
        return dict(width=width, height=height, black=round(dark/count, 6), ink=round(ink/count, 6),
                    sha256=hashlib.sha256(path.read_bytes()).hexdigest())


def visible(values):
    return values['black'] < .20 and values['ink'] > .001


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('folder', type=Path, help='Directory produced by device.py --screens')
    folder = parser.parse_args().folder
    run = json.loads((folder / 'device.json').read_text(encoding='utf-8'))
    if not run['completed'] or run['bundle'] != 'com.erp2.harmony.integration.lab' or not run['checks']:
        raise SystemExit('A complete device run is required')
    report = {}
    bad = []
    for item in run['checks']:
        filename = item['image']
        if Path(filename).name != filename or filename != item['screen'] + '.jpeg' or filename in report:
            raise SystemExit('Invalid screenshot name')
        values = brightness(folder / filename)
        report[filename] = values
        if not visible(values):
            bad.append(filename)
    (folder / 'frames.json').write_text(json.dumps(report,indent=2)+'\n', encoding='utf-8')
    if bad:
        raise SystemExit('Inspect blank or dark frames ' + ', '.join(bad))
    print('Images',len(report),'peak black fraction',max(r['black'] for r in report.values()),
          'min ink fraction',min(r['ink'] for r in report.values()))


if __name__ == '__main__':
    main()
