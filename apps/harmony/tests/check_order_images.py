"""Replay the synthetic order images. Check that a stale result or an unsafe click is refused."""
import argparse
from copy import deepcopy
import json
from pathlib import Path

from device_order_vision import check, confirm, image_at, verify


def reject(label,fn,*args):
    try:
        fn(*args)
    except (AssertionError,ValueError):
        print('PASS rejected', label)
    else:
        raise AssertionError('incorrectly accepted '+label)


def test(root):
    verify(root)

    def inspect(step,fragment,mode):
        response=json.loads((root/'vision'/(step+'.json')).read_text(encoding='utf-8'))
        data=deepcopy(response)
        found=[r for r in data['labels'] if fragment in r['text'].replace(' ','')]
        assert found, (step,fragment)
        if mode=='moved':
            found[0]['cx']=0
        elif mode=='duplicate':
            data['labels'].append(found[0])
        elif mode=='weak':
            found[0]['score']=0.1
        else:
            assert mode=='missing'
            for row in found:
                data['labels'].remove(row)
        reject(step+' '+mode+' '+fragment,check,image_at(root,step),data,step)

    inspect('editor','存草稿','moved')
    inspect('editor','长单验收客户','weak')
    inspect('editor','1.长单验收商品','missing')
    inspect('changed','存草稿','duplicate')
    inspect('changed','1,515.00','missing')
    inspect('changed','18.00','missing')
    inspect('reconcile','提交结果待核对','missing')
    inspect('reconcile','知道了','moved')
    inspect('guard','放弃','moved')
    inspect('saved','未审核','missing')
    editor=image_at(root,'editor')
    qty2=image_at(root,'qty2')
    record=json.loads((root/'vision/editor.json').read_text(encoding='utf-8'))
    reject('stale image',check,qty2,record,'qty2')
    reject('wrong quantity',check,editor,record,'qty2')
    reject('changed before touch',confirm,editor,qty2,(625,1607))
    reject('new sheet before touch',confirm,image_at(root,'changed'),image_at(root,'reconcile'),(808,2624))
    print('PASS 14 image guard checks')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root',type=Path)
    if not __debug__:
        parser.error('Assertions must be enabled')
    test(parser.parse_args().root)
