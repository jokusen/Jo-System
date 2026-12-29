#include <JoRDKSPriority.h>
#include <iostream>
#include <string>
#include <iomanip>
int main(){
  using namespace JoRDKSPriority;
  Gate sensor[]={Gate(kSensorIntervalMs),Gate(kSensorIntervalMs),Gate(kSensorIntervalMs),Gate(kSensorIntervalMs)};
  uint32_t ms;std::string model,id,flags;float p,t,r;
  unsigned accepted[4]={},limited=0,unknown=0,invalid=0;
  while(std::cin>>ms>>model>>id>>p>>t>>r>>flags){
    int i=known(model.c_str(),id.c_str());
    if(i<0){++unknown;continue;}
    Sample s{};
    if(!makeSample(i,p,t,r,flags.c_str(),s)){++invalid;continue;}
    if(!sensor[i].due(ms)){++limited;continue;}
    sensor[i].accepted(ms);++accepted[i];
    std::cout<<"sample "<<id<<" "<<ms<<" "<<s.pressureCentiKpa<<" "<<s.temperatureCentiC<<" "<<s.rssiDbm<<"\n";
  }
  std::cout<<"accepted "<<accepted[0]<<" "<<accepted[1]<<" "<<accepted[2]<<" "<<accepted[3]<<" limited "<<limited<<" unknown "<<unknown<<" invalid "<<invalid<<"\n";
  for(auto n:accepted)if(!n)return 2;
  return invalid?3:0;
}
