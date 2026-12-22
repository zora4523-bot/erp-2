"""Opt-in screenshot path for a 1316x2832 test emulator missing long-order accessibility nodes."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import time
from uuid import uuid4

STEPS = ('editor','qty2','qty3','qty4','qty5','changed','reconcile','resume','guard','saved')
MAIN = {'editor','changed','reconcile','saved'}


def image_at(root, step):
    assert step in STEPS
    return (root if step in MAIN else root/'vision')/(step+'.jpeg')


def check(path, response, step):
    from frames import brightness, visible
    from PIL import Image
    values = brightness(path)
    assert visible(values) and (values['width'], values['height']) == (1316,2832)
    assert step in STEPS and values['sha256'] == response['sha256']
    labels = response['labels']
    # After an interrupted write, the app may still show its network banner.
    # Only the editor content scrolls down. Its footer and modal remain pinned.
    banner = any('网络异常' in r['text'] and .05<r['cy']<.10 for r in labels)
    shift = .055 if banner and step in ('resume','saved') else 0

    def match(text, x, y, *, contains=False):
        found = []
        for item in labels:
            content = item['text'].replace(' ', '').replace('，', ',').replace('￥','¥')
            if (text in content if contains else text==content) and item['score']>=.25:
                if abs(item['cx']-x)<.058 and abs(item['cy']-y)<.03:
                    found.append(item)
        if len(found)!=1:
            raise ValueError('Unverified control or value in '+step+' '+text)
        label, = found
        return round(label['cx']*1316),round(label['cy']*2832)

    if step=='guard':
        match('单据还没保存',.18,.79)
        match('继续编辑',.19,.93)
        match('存草稿',.81,.93)
        return match('放弃',.50,.93)
    if step=='reconcile':
        match('提交结果待核对',.20,.76)
        match('未收到可靠的保存结果',.48,.82,contains=True)
        return match('知道了,先去核对',.50,.93)
    if step=='saved':
        match('销售订单',.41,.09+shift,contains=True)
        match('未审核',.80,.08+shift)
        match('长单验收客户',.20,.23+shift)
        match('逐行核对000',.24,.48+shift,contains=True)
        match('18.00',.87,.45+shift)
        return None

    qty = 6 if step=='resume' else STEPS.index(step)+1
    match('修改销售订单',.27,.09+shift,contains=True)
    match('长单验收客户',.23,.20+shift)
    match('1.长单验收商品',.22,.49+shift)
    match(str(qty),.30,.57+shift)
    match(str(qty*3)+'.00',.87,.49+shift)
    match(f'¥{1497+qty*3:,}.00',.15,.93)
    match('保存订单',.85,.93)
    save = match('存草稿',.61,.93)
    if step=='resume':
        return None
    if qty==6:
        return save

    # Test phone, Chinese, standard font, portrait. Check both arms of the first plus and
    # all four empty corners. Never touch a blind coordinate or the second product.
    with Image.open(path) as image:
        luma = image.convert('L')
        px = luma.load()
        x, y = 625,1607
        assert min(image.convert("RGB").getpixel((x-20,y-39))) > 240, "Button still highlighted"
        for i in (-13,-8,0,8,13):
            assert px[x+i,y]<178 and px[x,y+i]<178
        assert min(px[x+dx,y+dy] for dx in (-12,12) for dy in (-12,12))>220
    return x,y


class Inspection:
    def __init__(self, driver):
        assert __debug__ and driver.opts.hdc.endswith('.exe') and driver.opts.screens and driver.opts.test_replies
        self.driver=driver
        self.folder=driver.out/'vision'
        self.folder.mkdir()
        self.actions=[]

    def extra_frame(self,frame):
        d=self.driver
        path='/data/local/tmp/erp2-'+uuid4().hex+'.jpeg'
        try:
            d.shell('snapshot_display -f '+path)
            destination=subprocess.check_output(['wslpath','-w',str(frame)],text=True).strip()
            d.hdc('file','recv',path,destination)
        finally:
            d.shell('rm -f '+path)

    def take(self, step, title=''):
        assert STEPS[len(self.actions)]==step
        d=self.driver
        d.refresh()
        if not d.area:
            raise RuntimeError('Trusted test Web surface missing')
        frame=image_at(d.out, step)
        if step in MAIN:
            d.record(step,title)
        else:
            self.extra_frame(frame)
        if not frame.is_file() or frame.stat().st_size<2048:
            raise RuntimeError('Frame missing')
        token=sha256(frame.read_bytes()).hexdigest()
        reply=self.folder/(step+'.json')
        assert not reply.exists()
        (self.folder/(step+'.ready')).write_text(token+'\n',encoding='ascii')
        print('WAIT local OCR',step,token,flush=True)
        end=time.monotonic()+90
        while not reply.is_file():
            if time.monotonic()>end:
                raise TimeoutError('Run the local screenshot reader')
            time.sleep(.2)
        answer=json.loads(reply.read_text(encoding='utf-8'))
        point=check(frame,answer,step)
        assert answer['sha256']==token
        self.actions.append(dict(step=step,sha256=token,point=point))
        print('PASS order image',step,point,flush=True)
        return point

    def tap(self,point):
        x,y=point
        d=self.driver
        # Confirm foreground and image still match before any touch.
        d.refresh()
        if not d.area:
            raise RuntimeError('Lost the test application')
        previous=image_at(d.out,self.actions[-1]['step'])
        fresh=self.folder/(self.actions[-1]['step']+'-touch.jpeg')
        self.extra_frame(fresh)
        confirm(previous, fresh, point)
        d.action(f'click {x} {y}')

    def edit(self,checks,started):
        time.sleep(2.4)
        point=self.take('editor','编辑页合计 1,500 元')
        checks['observedOpenMs']=round(1000*(time.monotonic()-started))
        for step in STEPS[1:6]:
            self.tap(point)
            # The simulator may keep the blue touch highlight visible beyond the first
            # frame containing the new amount. Wait before taking the evidence, never
            # relax the before-touch comparison or retry a mutation.
            time.sleep(2.1)
            point=self.take(step,'首行增加五瓶，合计 1,515 元')
        self.tap(point)
        # ui.tsx keeps error toasts visible for six seconds after the request. Inspect the persistent modal.
        time.sleep(9.5)
        self.ack=self.take('reconcile','提交结果待核对')

    def close(self):
        # Called only after the independent session has verified exactly one successful PUT.
        self.tap(self.ack)
        time.sleep(.8)
        self.take('resume')
        self.driver.key_back()
        time.sleep(.8)
        self.tap(self.take('guard'))
        time.sleep(2.0)

    def saved(self):
        self.take('saved','逐行核对五百条备注、数量和单价')
        (self.folder/'steps.json').write_text(json.dumps(self.actions,indent=2)+'\n',encoding='utf-8')
        verify(self.driver.out)


def confirm(before,after,point):
    from PIL import Image, ImageChops
    x,y=point
    with Image.open(before) as a, Image.open(after) as b:
        assert a.size==b.size==(1316,2832)
        # Ignore the clock and status bar. A new sheet, scroll or changed target aborts the run.
        diff=ImageChops.difference(a.convert('L'),b.convert('L'))
        for region in ((0,170,1316,2734),(x-75,y-55,x+75,y+55)):
            hist=diff.crop(region).histogram()
            assert sum(hist[32:])<sum(hist)*.0003, 'Frame changed before input'


def verify(root):
    folder=Path(root)/'vision'
    rows=json.loads((folder/'steps.json').read_text(encoding='utf-8'))
    assert [r['step'] for r in rows]==list(STEPS)
    for row in rows:
        step=row['step']
        answer=json.loads((folder/(step+'.json')).read_text(encoding='utf-8'))
        assert row['sha256']==answer['sha256']==(folder/(step+'.ready')).read_text(encoding='ascii').strip()
        frame=image_at(root, step)
        point=check(frame,answer,step)
        assert row['point']==(list(point) if point else None)
        if point:
            confirm(frame,folder/(step+'-touch.jpeg'),point)
    print('PASS',len(rows),'synthetic order frames and',sum(bool(r['point']) for r in rows),'pre-touch checks')


if __name__=='__main__':
    import sys
    if not __debug__ or len(sys.argv)!=2:
        raise SystemExit('Provide a completed order directory with assertions enabled')
    verify(Path(sys.argv[1]))
