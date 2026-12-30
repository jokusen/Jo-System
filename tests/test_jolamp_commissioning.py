# SPDX-License-Identifier: EUPL-1.2
import unittest, struct, json
from pathlib import Path
from JoLamp.hybrid.artnet_frame import frame, artdmx, pixel_channels
class Commissioning(unittest.TestCase):
    def test_explicit_universe(self):
        with self.assertRaises(TypeError): artdmx(frame())
    def test_dev_all_addresses(self):
        data=frame(mode=192,dimmer=1,pixels=[(i,i+1,i+2,i+3) for i in range(42)])
        for address in range(1,335):
            b=artdmx(data,universe=11,address=address)
            self.assertEqual(struct.unpack_from('<H',b,14)[0],11)
            self.assertEqual(b[18+address-1:18+address-1+179],data)
            self.assertEqual(len(b)-18,struct.unpack_from('>H',b,16)[0])
    def test_fixture(self):
        from JoLamp.hybrid.artnet_frame import CHANNELS, WIDTH, HEIGHT
        self.assertEqual(CHANNELS, 179)
        self.assertEqual((WIDTH, HEIGHT), (6, 7))
        self.assertEqual(pixel_channels(5, 6)[-1], 179)
    def test_color_and_pixel_offsets(self):
        for y in range(7):
            for x in range(6):
                pixels=[(0,0,0,0)]*42
                i=y*6+x
                for c in range(4):
                    pixels[i]=tuple(1 if j==c else 0 for j in range(4))
                    d=frame(mode=192,dimmer=1,pixels=pixels)
                    self.assertEqual(d[pixel_channels(x,y)[c]-1],1)
                    self.assertEqual(sum(d[11:]),1)
    def test_black_frame(self):
        d=frame(mode=64,dimmer=0,color=(0,0,0,0))
        self.assertEqual(d[0],0)
        self.assertEqual(sum(d[11:]),0)
if __name__=='__main__': unittest.main()
