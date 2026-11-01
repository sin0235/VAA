#include "Arduino.h"
#include <cassert>
#include <iostream>
#include <chrono>
#include <thread>
#include <unistd.h>
#include <fcntl.h>
unsigned long ticks=0;
int levels[20];
SerialPort Serial;
#include "../../firmware/uno/vaa_bridge/vaa_bridge.ino"
void send(const std::string& text){for(char c:text+"\n")Serial.input.push_back(c);loop();}
void advance(unsigned long n){ticks+=n;loop();}
int main(int argc, char**){
 if(argc>1){
  for(int &v:levels)v=HIGH;
  fcntl(0,F_SETFL,O_NONBLOCK);
  auto origin=std::chrono::steady_clock::now();
  setup();
  unsigned long runAt=0;
  while(true){
   ticks=std::chrono::duration_cast<std::chrono::milliseconds>(std::chrono::steady_clock::now()-origin).count();
   char buffer[256];int count=read(0,buffer,sizeof(buffer));
   for(int i=0;i<count;++i)Serial.input.push_back(buffer[i]);
   if(argc>2){
    if(running && runAt==0)runAt=ticks;
    unsigned long elapsed=ticks-runAt;
    levels[7]=(running && runAt && ((elapsed>=1000 && elapsed<3000) || (elapsed>=4000 && elapsed<7000))) ? LOW : HIGH;
   }else if(running)levels[7]=LOW;
   loop();
   if(!Serial.output.empty()){std::cout<<Serial.output<<std::flush;Serial.output.clear();}
   std::this_thread::sleep_for(std::chrono::milliseconds(1));
  }
 }

 for(int &v:levels)v=HIGH;
 setup(); assert(levels[6]==LOW); advance(150); assert(levels[6]==HIGH);
 send("VAA_HELLO 0123456789abcdef"); advance(150);
 assert(Serial.output.find("VAA_READY 2.1.0")!=std::string::npos);
 send("VAA_CMD 0123456789abcdef 1 START"); assert(levels[5]==LOW);advance(150);
 assert(running); assert(Serial.output.find("VAA_ACK 0123456789abcdef 1 START")!=std::string::npos);
 levels[7]=LOW; loop();advance(19);assert(!sensorState[0]);advance(1);assert(sensorState[0]);
 assert(Serial.output.find(" 1 1\n")!=std::string::npos);
 send("VAA_CMD 0123456789abcdef 2 RED");assert(levels[2]==LOW);advance(150);
 send("VAA_CMD 0123456789abcdef 2 RED"); assert(levels[2]==HIGH);
 send("VAA_CMD 0123456789abcdef 3 BLUE");assert(levels[3]==LOW);
 send("VAA_CMD 0123456789abcdef 4 STOP");assert(levels[3]==HIGH && levels[6]==LOW);advance(150);assert(!running);
 send("VAA_PING 0123456789abcdef");send("VAA_CMD 0123456789abcdef 5 START");advance(150);
 advance(2001);assert(!running && levels[6]==LOW && !session[0]);advance(150);
 assert(Serial.output.find("WATCHDOG")!=std::string::npos);
 send(std::string(150,'x'));send("VAA_HELLO fedcba9876543210");advance(150);
 assert(std::string(session)=="fedcba9876543210");
 std::cout<<"PASS firmware: sensor debounce, ACK, duplicate, Stop priority, watchdog, overflow\n";
}
