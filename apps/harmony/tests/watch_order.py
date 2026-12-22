"""Read only the explicitly selected synthetic order frames. Run on a Mac with a local Swift toolchain."""
import argparse
from base64 import b64encode
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import tempfile

from device_order_vision import STEPS, check, image_at


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--config',required=True,type=Path,help='Existing ssh config')
    p.add_argument('--server',required=True,help='Configured alias of the test server')
    p.add_argument('folder',type=Path,help='WSL /mnt/c/.../postcommit... output folder')
    args=p.parse_args()
    root=args.folder
    if (not __debug__ or not re.fullmatch('[A-Za-z0-9][A-Za-z0-9_.-]*',args.server)
            or not re.fullmatch(r'/mnt/[a-z]/(?:[a-zA-Z0-9_-]+/)+postcommit[0-9a-z]+',str(root))):
        p.error('Use a private synthetic test folder on a configured WSL test server')
    ssh=['ssh','-F',str(args.config),'-o','LogLevel=ERROR','-o','StrictHostKeyChecking=yes',
         '-o','BatchMode=yes','-o','ConnectTimeout=15',args.server]

    def run(command,data=b'',timeout=30):
        # Some Windows ssh servers forward their command through cmd. Send the script
        # through standard input instead. No untrusted path or raw OCR text becomes code.
        if data:
            command='printf %s '+b64encode(data).decode('ascii')+' | base64 -d | '+command
        script=('set -euo pipefail\n'+command+'\n').encode('ascii')
        return subprocess.run(ssh+['bash -s'],input=script,check=True,
                              stdout=subprocess.PIPE,timeout=timeout).stdout

    with tempfile.TemporaryDirectory(prefix='erp2-order-') as folder:
        tool=Path(folder)/'read'
        subprocess.run(['swiftc',str(Path(__file__).with_name('order.swift')),'-o',str(tool)],check=True)
        for step in STEPS:
            base=root/'vision'/step
            file=image_at(root,step)
            print('WAIT',step,flush=True)
            expected=run(f'for i in $(seq 1 320); do if test -s {base}.ready; then cat {base}.ready; exit; fi; sleep .4; done; exit 2',
                         timeout=155).decode('ascii').strip()
            src=run('cat '+str(file))
            assert sha256(src).hexdigest()==expected
            local=Path(folder)/(step+'.jpeg')
            local.write_bytes(src)
            data=subprocess.check_output([str(tool),str(local)],timeout=30)
            action=check(local,json.loads(data),step)
            run(f'(set -C; test ! -e {base}.json; cat >{base}.part; mv -n {base}.part {base}.json)',data)
            print('PASS',step,expected,action,flush=True)


if __name__=='__main__':
    main()
