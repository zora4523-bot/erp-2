"""Compare two unsigned HAP builds. Read-only: compare each member and account for every byte difference."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import struct
from zipfile import ZipFile


def timestamps(archive, data):
    # Locate only the 4-byte DOS date/time slots in local and central headers.
    # Require standard (non-ZIP64) central headers for these small test HAPs.
    cursor=archive.start_dir
    slots=set()
    for info in archive.infolist():
        off=info.header_offset
        assert data[off:off+4]==b'PK\x03\x04' and data[cursor:cursor+4]==b'PK\x01\x02'
        assert off==struct.unpack_from('<I',data,cursor+42)[0]
        assert data[off+10:off+14]==data[cursor+12:cursor+16]
        slots.update(range(off+10,off+14))
        slots.update(range(cursor+12,cursor+16))
        cursor+=46+sum(struct.unpack_from('<HHH',data,cursor+28))
    assert data[cursor:cursor+4]==b'PK\x05\x06' and len(slots)==8*len(archive.namelist())
    return slots


def compare(first, second):
    if not __debug__:
        raise ValueError('Enable assertions')
    a,b=first.read_bytes(),second.read_bytes()
    assert len(a)==len(b)
    with ZipFile(first) as f,ZipFile(second) as g:
        assert f.namelist()==g.namelist() and len(f.namelist())==len(set(f.namelist()))
        assert 'ets/modules.abc' in f.namelist() and 'resources/rawfile/app.js' in f.namelist()
        members={}
        for name in f.namelist():
            v=f.read(name)
            assert v==g.read(name),name
            members[name]=sha256(v).hexdigest()
        eligible=timestamps(f,a)
        assert eligible==timestamps(g,b)
    changed={i for i,(x,y) in enumerate(zip(a,b,strict=True)) if x!=y}
    assert changed<=eligible, sorted(changed-eligible)[:5]
    return dict(originalSha256=sha256(a).hexdigest(),rebuiltSha256=sha256(b).hexdigest(),
                equalArchives=not changed, timestampBytesDiffering=len(changed), bytes=len(a),
                sameMembers=len(members), members=members)


if __name__=='__main__':
    command=argparse.ArgumentParser(description=__doc__)
    command.add_argument('original',type=Path)
    command.add_argument('rebuilt',type=Path)
    command.add_argument('--out',type=Path)
    args=command.parse_args()
    result=compare(args.original,args.rebuilt)
    if args.out:
        args.out.write_text(json.dumps(result,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
    print('PASS',args.original.name,result['sameMembers'],'equal members, differing timestamp bytes',
          result['timestampBytesDiffering'],'other differences 0')
