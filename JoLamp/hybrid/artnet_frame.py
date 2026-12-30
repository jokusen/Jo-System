# SPDX-License-Identifier: EUPL-1.2
"""JoLamp 179-channel frame encoder. No network I/O; suitable for JoStage integration."""
from struct import pack
WIDTH=6
HEIGHT=7
CHANNELS=179
def pixel_channels(x,y):
    if type(x) is not int or type(y) is not int or not (0<=x<WIDTH and 0<=y<HEIGHT):raise ValueError("pixel outside cylinder")
    return tuple(range(12+4*(y*WIDTH+x),16+4*(y*WIDTH+x)))
def frame(*,mode=0,dimmer=0,color=(0,0,0,0),preset=11,speed=95,intensity=145,palette=11,transition=0,pixels=None):
    if len(color)!=4:raise ValueError("RGBW needs four values")
    d=bytearray((dimmer,mode,*color,preset,speed,intensity,palette,transition))
    if pixels is None:pixels=[(0,0,0,0)]*42
    if len(pixels)!=42 or any(len(p)!=4 for p in pixels):raise ValueError("expected 42 RGBW tuples")
    for p in pixels:d.extend(p)
    if 1<=mode<64 or 128<=mode<192:
        if preset not in range(8,13):raise ValueError("preset not approved for matrix")
    assert len(d)==CHANNELS
    return bytes(d)
def artdmx(data,*,universe,address=1,sequence=1):
    if len(data)!=CHANNELS or any(type(v) is not int for v in (address,universe,sequence)) or not 1<=address<=334 or not 0<=universe<=32767 or not 0<=sequence<=255:raise ValueError("invalid Art-Net bounds")
    d=bytes(address-1)+data
    if len(d)%2:d+=b'\0'
    return b'Art-Net\0'+pack('<H',0x5000)+pack('>H',14)+bytes((sequence,0))+pack('<H',universe)+pack('>H',len(d))+d
if __name__=='__main__':
    from struct import unpack
    d=frame(mode=192,pixels=[(i,0,0,0) for i in range(42)],dimmer=28)
    assert len(d)==179 and d[11]==0 and d[175]==41
    assert pixel_channels(0,0)==(12,13,14,15)
    assert pixel_channels(5,6)==(176,177,178,179)
    assert len({c for y in range(7) for x in range(6) for c in pixel_channels(x,y)})==168
    for a in range(1,335):
        b=artdmx(d,universe=11,address=a)
        n=unpack('>H',b[16:18])[0]
        assert n%2==0 and n<=512 and len(b)==18+n and b[18+a-1:18+a-1+179]==d
    for a in (0,335,512):
        try:artdmx(d,universe=11,address=a)
        except ValueError:pass
        else:raise AssertionError(a)
    print("Art-Net encoder: all 334 start addresses, 42 logical RGBW pixels and invalid boundaries passed. No packets sent.")
