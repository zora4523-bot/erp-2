"""Tie guided modal error checks to a fresh frame when ArkWeb omits a toast from its UI tree."""
from hashlib import sha256
import json
from time import monotonic, sleep


def red_alert(path):
    # Pillow is only needed for emulator capture, not offline picker control tests.
    from PIL import Image
    with Image.open(path) as frame:
        rgb=frame.convert('RGB')
        w,h=rgb.size
        colors=rgb.crop((w//8,h//20,7*w//8,h//5)).getdata()
        return sum(1 for r,g,b in colors if 125<=r<=200 and g<70 and b<70 and r>3*g)>w*h//400


def warning(driver, tag, button, expected):
    driver.wait(button,'button')
    sleep(.55)
    driver.refresh()
    assert driver.find(button,'button')
    driver.record(tag,expected)
    frame=driver.out/(tag+'.jpeg')
    if not red_alert(frame):
        raise RuntimeError('No red message in the saved frame')
    visible=any(expected in label for label,_,_ in driver.nodes)
    proof=dict(sha256=sha256(frame.read_bytes()).hexdigest(),message=expected,inTree=visible)
    if not visible:
        # In a modal, a toast can be composited outside the accessible sheet.
        # A red region is insufficient. Require the exact visible message transcribed independently.
        transcription=driver.out/(tag+'.txt')
        assert not transcription.exists()
        print('WAIT inspect',frame.name,'and transcribe its warning into',transcription.name,flush=True)
        deadline=monotonic()+240
        while not transcription.exists():
            if monotonic()>deadline:
                raise TimeoutError('Warning needs visual verification')
            sleep(.4)
        assert transcription.read_text(encoding='utf-8').strip()==expected
    (driver.out/(tag+'-warning.json')).write_text(json.dumps(proof,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print('PASS warning',tag,'UI tree' if visible else 'visual verification',flush=True)
