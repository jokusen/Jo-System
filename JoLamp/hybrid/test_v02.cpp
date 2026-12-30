// SPDX-License-Identifier: EUPL-1.2-or-later
#include "jolamp_v02.h"
#include <cassert>
#include <iostream>
using namespace jolamp_v02;
int main(){
 unsigned count=0;
 uint8_t d[jolamp::channels]={};
 for(unsigned m=0;m<256;++m)for(unsigned p=0;p<256;++p){
   Gate g;g.arm(10);d[0]=0;d[1]=m;d[6]=p;
   assert(g.receive(d,sizeof(d),11,g.epoch)==Decision::Dark);
   assert(g.state==State::LockedDark&&!g.mayPersist());
   d[0]=28;d[1]=128;d[6]=11;
   assert(g.receive(d,sizeof(d),12,g.epoch)==Decision::Dark);++count;
 }
 Gate g;assert(!g.mayPersist());assert(g.receive(d,sizeof(d),0,g.epoch)==Decision::Dark);
 g.local();assert(g.mayPersist());assert(g.receive(d,sizeof(d),1,g.epoch)==Decision::Ignore);
 g.arm(100);auto e=g.epoch;assert(!g.mayPersist());assert(!g.permitPendingPreset(e));
 assert(g.receive(d,sizeof(d),101,e)==Decision::Apply);assert(g.permitPendingPreset(e));
 assert(g.tick(2600)==Decision::Ignore);assert(g.tick(2601)==Decision::Dark);assert(!g.permitPendingPreset(e));
 g.arm(3000);assert(g.receive(d,sizeof(d),3001,e)==Decision::Ignore);
 assert(g.receive(d,sizeof(d),3002,g.epoch)==Decision::Apply);
 assert(g.tick(3003,false)==Decision::Dark);
 g.arm(0xfffffff0u);assert(g.receive(d,sizeof(d),0xfffffff1u,g.epoch)==Decision::Apply);
 assert(g.tick(0xfffffff1u+2499u)==Decision::Ignore);assert(g.tick(0xfffffff1u+2500u)==Decision::Dark);
 g.arm(0);assert(g.receive(d,178,100,g.epoch)==Decision::Ignore);assert(g.tick(2500)==Decision::Dark);
 g.arm(0);d[1]=0;assert(g.receive(d,sizeof(d),1,g.epoch)==Decision::Dark);
 d[1]=fireMode;d[6]=11;d[9]=11;d[14]=fireMarker;
 for(unsigned i=0;i<256;++i){d[11]=i;d[12]=255-i;d[13]=i;assert(extendedFire(d,sizeof(d)));auto f=fireParameters(d);assert(f.height==i&&f.wind==255-i&&f.spread==(i*31+127)/255);++count;}
 g.arm(0);d[14]=0;assert(g.receive(d,sizeof(d),1,g.epoch)==Decision::Ignore);d[14]=fireMarker;
 assert(g.receive(d,sizeof(d),2,g.epoch)==Decision::Apply);
 d[9]=255;assert(g.receive(d,sizeof(d),3,g.epoch)==Decision::Ignore);d[9]=11;
 Inbox box;uint8_t out[jolamp::channels];uint64_t oe=0;
 assert(box.offer(d,sizeof(d),g.epoch));d[0]=0;d[6]=255;assert(box.offer(d,sizeof(d),g.epoch));
 d[0]=28;d[6]=11;assert(!box.offer(d,sizeof(d),g.epoch));assert(box.take(out,oe));
 for(auto v:out){assert(v==0);}assert(!box.take(out,oe));assert(box.offer(d,sizeof(d),g.epoch));
 assert(box.take(out,oe)&&out[0]==28&&oe==g.epoch);
 std::cout<<count<<" exhaustive cases plus lease, epoch, local, malformed, boot and inbox checks PASS\n";
}
