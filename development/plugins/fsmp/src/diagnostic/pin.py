"""Generate the optional compile-time hash for one freshly built private provider."""
import hashlib
from pathlib import Path
import sys

def pin(dll,output):
    if dll.name.lower()!='hdtsmp64.dll':
        raise ValueError('Expected the diagnostic FSMP DLL')
    image=dll.read_bytes()
    if not image.startswith(b'MZ') or b'AutotestContactApi001\x00' not in image:
        raise ValueError('Missing diagnostic export')
    values=','.join(str(x) for x in hashlib.sha256(image).digest())
    output.mkdir(parents=True,exist_ok=False)
    (output/'DiagnosticPin.h').write_text(
        'inline constexpr claw::fsmp::ImageDigest autotestDiagnosticDigest{'+values+'};\n',encoding='ascii')

if __name__=='__main__':
    pin(Path(sys.argv[1]),Path(sys.argv[2]))
