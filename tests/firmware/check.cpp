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
  while(true){
   ticks=std::chrono::duration_cast<std::chrono::milliseconds>(std::chrono::steady_clock::now()-origin).count();
   char buffer[256];int count=read(0,buffer,sizeof(buffer));
   for(int i=0;i<count;++i)Serial.input.push_back(buffer[i]);
   loop();
   if(!Serial.output.empty()){std::cout<<Serial.output<<std::flush;Serial.output.clear();}
   std::this_thread::sleep_for(std::chrono::milliseconds(1));
  }
 }

 for(int &v:levels)v=HIGH;
 setup();
 assert(!running && levels[6]==RELAY_ON && levels[2]==RELAY_OFF && levels[3]==RELAY_OFF && levels[4]==RELAY_OFF && levels[5]==RELAY_OFF);
 advance(150);
 assert(levels[6]==RELAY_OFF);
 send("VAA_HELLO 0123456789abcdef"); advance(150);
 assert(Serial.output.find("VAA_READY 4.3.2 0123456789abcdef DIRECT_5_S2")!=std::string::npos);
 assert(!running && levels[5]==RELAY_OFF);

 // Reject color while stopped
 send("VAA_CMD 0123456789abcdef 1 RED");
 assert(Serial.output.find("1 STOPPED")!=std::string::npos);

 // START
 send("VAA_CMD 0123456789abcdef 2 START");
 assert(running && levels[5]==RELAY_ON);
 assert(Serial.output.find("VAA_ACK 0123456789abcdef 2 START")!=std::string::npos);
 advance(149);
 assert(running && levels[5]==RELAY_ON);
 send("VAA_CMD 0123456789abcdef 2 START");
 advance(1);
 assert(running && levels[5]==RELAY_OFF);
 send("VAA_CMD 0123456789abcdef 2 START");
 assert(running && levels[5]==RELAY_OFF);

 // 1. RED -> queued in q1, immediate ACK, D7 triggers D2 for 350ms
 send("VAA_CMD 0123456789abcdef 3 RED");
 assert(Serial.output.find("VAA_ACK 0123456789abcdef 3 RED")!=std::string::npos);
 assert(q1.count==1 && levels[2]==RELAY_OFF);
 assert(Serial.output.find("VAA_ARRIVED 0123456789abcdef 3")==std::string::npos);
 levels[7]=LOW; loop(); advance(24); assert(!sensorState[0]); advance(1); assert(sensorState[0]);
 // 40ms dropout glitch must not release D7
 levels[7]=HIGH; loop(); advance(40); assert(sensorState[0]);
 levels[7]=LOW; loop(); advance(25); assert(sensorState[0]);
 assert(levels[2]==RELAY_ON && levels[3]==RELAY_OFF && q1.count==0 && q2.count==0);
 assert(Serial.output.find("VAA_ARRIVED 0123456789abcdef 3 D7")!=std::string::npos);
 assert(Serial.output.find("VAA_PULSED 0123456789abcdef 3 D2")==std::string::npos);
 advance(300); assert(levels[2]==RELAY_OFF);
 assert(Serial.output.find("VAA_PULSED 0123456789abcdef 3 D2")!=std::string::npos);
 levels[7]=HIGH; loop(); advance(60); assert(!sensorState[0]);

 // 2. Two back-to-back products: BLUE first, RED second -> simultaneous D3 (D8) + D2 (D7) push!
 send("VAA_PING 0123456789abcdef");
 send("VAA_CMD 0123456789abcdef 4 BLUE");
 send("VAA_CMD 0123456789abcdef 5 RED");
 assert(q1.count==2);
 // BLUE passes D7 -> does NOT fire D2, moves to q2
 levels[7]=LOW; loop(); advance(25);
 assert(levels[2]==RELAY_OFF && q1.count==1 && q2.count==1);
 levels[7]=HIGH; loop(); advance(60);
 // Now RED arrives at D7 and BLUE arrives at D8 simultaneously
 levels[7]=LOW; levels[8]=LOW; loop(); advance(25);
 assert(levels[2]==RELAY_ON && levels[3]==RELAY_ON && levels[4]==RELAY_OFF && levels[5]==RELAY_OFF);
 advance(349); assert(levels[2]==RELAY_ON && levels[3]==RELAY_ON);
 advance(1); assert(running && levels[2]==RELAY_OFF && levels[3]==RELAY_OFF && levels[5]==RELAY_OFF);
 levels[7]=HIGH; levels[8]=HIGH; loop(); advance(60);

 // 3. YELLOW -> passes D7 (to q2), passes D8 -> does NOT fire D2/D3, pulses D4 indicator 150ms
 send("VAA_PING 0123456789abcdef");
 send("VAA_CMD 0123456789abcdef 6 YELLOW");
 levels[7]=LOW; loop(); advance(25);
 assert(levels[2]==RELAY_OFF && levels[3]==RELAY_OFF && levels[4]==RELAY_OFF && q2.count==1);
 levels[7]=HIGH; loop(); advance(60);
 levels[8]=LOW; loop(); advance(25);
 assert(levels[2]==RELAY_OFF && levels[3]==RELAY_OFF && levels[4]==RELAY_ON);
 advance(150); assert(levels[4]==RELAY_OFF);
 levels[8]=HIGH; loop(); advance(60);

 // 3b. Dynamic VAA_CFG timing: 120ms push delay + 400ms push duration
 send("VAA_PING 0123456789abcdef");
 send("VAA_CFG 0123456789abcdef 120 400");
 assert(Serial.output.find("VAA_CFG_OK 0123456789abcdef 120 400")!=std::string::npos);
 send("VAA_CMD 0123456789abcdef 7 RED");
 levels[7]=LOW; loop(); advance(25);
 assert(levels[2]==RELAY_OFF);
 advance(119); assert(levels[2]==RELAY_OFF);
 advance(1); assert(levels[2]==RELAY_ON);
 advance(399); assert(levels[2]==RELAY_ON);
 advance(1); assert(levels[2]==RELAY_OFF);
 levels[7]=HIGH; loop(); advance(60);
 send("VAA_CFG 0123456789abcdef 0 350");

 // An expired entry stops the conveyor instead of shifting the next color.
 send("VAA_CMD 0123456789abcdef 8 RED");
 assert(q1.count==1);
 for(int i=0;i<15;++i){ send("VAA_PING 0123456789abcdef"); advance(1000); }
 assert(!running && q1.count==0 && levels[5]==RELAY_OFF);
 assert(Serial.output.find("QUEUE_EXPIRED")!=std::string::npos);

 send("VAA_HELLO 0123456789abcdef"); advance(150);
 send("VAA_CMD 0123456789abcdef 1 START");
 for(int id=2;id<=10;++id) send("VAA_CMD 0123456789abcdef "+std::to_string(id)+" RED");
 assert(!running && levels[2]==RELAY_OFF && levels[5]==RELAY_OFF);
 assert(Serial.output.find("QUEUE_FULL_D7")!=std::string::npos);

 send("VAA_HELLO 0123456789abcdef"); advance(150);
 send("VAA_CMD 0123456789abcdef 1 START");
 assert(levels[5]==RELAY_ON);
 levels[8]=LOW;loop();advance(25);
 assert(!running && levels[3]==RELAY_OFF && levels[5]==RELAY_OFF && levels[6]==RELAY_ON);
 assert(Serial.output.find("UNMATCHED_D8")!=std::string::npos);
 levels[8]=HIGH;loop();advance(60);

 send("VAA_HELLO 0123456789abcdef"); advance(150);
 send("VAA_CMD 0123456789abcdef 1 START");
 Serial.output.clear();
 send("VAA_CFG 0123456789abcdef 200 350");
 send("VAA_CMD 0123456789abcdef 2 RED");
 send("VAA_CMD 0123456789abcdef 3 RED");
 levels[7]=LOW;loop();advance(25);
 assert(levels[2]==RELAY_OFF);
 levels[7]=HIGH;loop();advance(60);
 levels[7]=LOW;loop();advance(25);
 assert(!running && levels[2]==RELAY_OFF && !pinActive[0]);
 assert(Serial.output.find("PULSE_OVERLAP")!=std::string::npos);
 assert(Serial.output.find("VAA_ARRIVED 0123456789abcdef 3 D7")!=std::string::npos);
 assert(Serial.output.find("VAA_PULSED")==std::string::npos);
 levels[7]=HIGH;loop();advance(60);

 send("VAA_HELLO 0123456789abcdef"); advance(150);
 send("VAA_CMD 0123456789abcdef 1 START");
 Serial.output.clear();
 send("VAA_CMD 0123456789abcdef 2 RED");
 levels[7]=LOW;loop();advance(25);
 assert(levels[2]==RELAY_OFF && pinActive[0]);
 advance(550);
 assert(!running && levels[2]==RELAY_OFF);
 assert(Serial.output.find("PULSE_MISSED")!=std::string::npos);
 assert(Serial.output.find("VAA_PULSED")==std::string::npos);
 levels[7]=HIGH;loop();advance(60);

 send("VAA_HELLO 0123456789abcdef"); advance(150);
 send("VAA_CFG 0123456789abcdef 0 350");
 send("VAA_CMD 0123456789abcdef 1 START");
 advance(4001);
 assert(!running && levels[5]==RELAY_OFF && levels[6]==RELAY_ON && !session[0]);
 assert(Serial.output.find("WATCHDOG")!=std::string::npos);
 advance(150);

 // 6. Stationary relay tests: TEST_R (D2), TEST_B (D3), TEST_Y (D4)
 send("VAA_HELLO fedcba9876543210"); advance(150);
 send("VAA_CMD fedcba9876543210 1 TEST_R");
 assert(!running && levels[2]==RELAY_ON && levels[3]==RELAY_OFF && levels[5]==RELAY_OFF);
 advance(350); assert(levels[2]==RELAY_OFF && Serial.output.find("1 TEST_R")!=std::string::npos);
 send("VAA_PING fedcba9876543210");
 send("VAA_CMD fedcba9876543210 2 TEST_B");
 assert(!running && levels[3]==RELAY_ON && levels[2]==RELAY_OFF);
 advance(350); assert(levels[3]==RELAY_OFF && Serial.output.find("2 TEST_B")!=std::string::npos);
 send("VAA_PING fedcba9876543210");
 send("VAA_CMD fedcba9876543210 3 TEST_Y");
 assert(!running && levels[4]==RELAY_ON && levels[2]==RELAY_OFF && levels[3]==RELAY_OFF);
 advance(150); assert(levels[4]==RELAY_OFF && Serial.output.find("3 TEST_Y")!=std::string::npos);

 // Red continues to D8 in signal testing while the following yellow keeps its own ID.
 send("VAA_HELLO 1234567890abcdef"); advance(150);
 Serial.output.clear();
 send("VAA_MODE 1234567890abcdef SIGNALS");
 assert(signalsOnly && Serial.output.find("VAA_MODE_OK 1234567890abcdef SIGNALS")!=std::string::npos);
 send("VAA_CMD 1234567890abcdef 1 START");
 send("VAA_MODE 1234567890abcdef PHYSICAL");
 assert(signalsOnly && running);
 send("VAA_CMD 1234567890abcdef 2 RED");
 send("VAA_CMD 1234567890abcdef 3 YELLOW");
 levels[7]=LOW; loop(); advance(25);
 assert(q2.count==1 && levels[2]==RELAY_ON);
 levels[7]=HIGH; loop(); advance(350);
 levels[8]=LOW; loop(); advance(25);
 assert(running && q2.count==0 && levels[3]==RELAY_OFF && levels[4]==RELAY_OFF);
 assert(Serial.output.find("VAA_PASSED 1234567890abcdef 2 D8")!=std::string::npos);
 assert(Serial.output.find("VAA_ARRIVED 1234567890abcdef 2 D8")==std::string::npos);
 levels[8]=HIGH; loop(); advance(60);
 levels[7]=LOW; loop(); advance(25);
 levels[7]=HIGH; loop(); advance(60);
 levels[8]=LOW; loop(); advance(25);
 assert(running && levels[4]==RELAY_ON);
 assert(Serial.output.find("VAA_ARRIVED 1234567890abcdef 3 D8")!=std::string::npos);
 levels[8]=HIGH; loop(); advance(150);
 assert(Serial.output.find("VAA_PULSED 1234567890abcdef 3 D4")!=std::string::npos);
 levels[8]=LOW; loop(); advance(25);
 assert(!running && Serial.output.find("UNMATCHED_D8")!=std::string::npos);
 send("VAA_HELLO 1234567890abcdee"); advance(150);
 assert(!signalsOnly && levels[5]==RELAY_OFF);
 levels[8]=HIGH; loop(); advance(60);

 send("VAA_HELLO 1234567890abcdef"); advance(150);
 send("VAA_MODE 1234567890abcdef SIGNALS");
 send("VAA_CMD 1234567890abcdef 1 START");
 send("VAA_CMD 1234567890abcdef 2 RED");
 send("VAA_CMD 1234567890abcdef 3 RED");
 assert(running && q1.count==2);
 levels[7]=LOW; loop(); advance(25);
 levels[7]=HIGH; loop(); advance(325);
 levels[7]=LOW; loop(); advance(25);
 assert(running && levels[2]==RELAY_OFF && pinActive[0]);
 advance(24); assert(levels[2]==RELAY_OFF);
 advance(1); assert(levels[2]==RELAY_ON);
 advance(350); assert(levels[2]==RELAY_OFF);

 // A 10 ms raw clear bounce at D7 leaves the second red registered only once.
 levels[7]=HIGH; loop(); advance(10);
 levels[7]=LOW; loop(); advance(25);
 assert(running && q2.count==2);

 // D8 consumes red. A 50 ms clear gap followed by a stable active edge must stop.
 levels[8]=LOW; loop(); advance(25);
 assert(q2.count==1 && running);
 levels[8]=HIGH; loop(); advance(50);
 levels[8]=LOW; loop(); advance(24);
 assert(running);
 advance(1);
 assert(!running && levels[5]==RELAY_OFF && levels[3]==RELAY_OFF && levels[4]==RELAY_OFF);
 assert(Serial.output.find("SHORT_GAP_D8")!=std::string::npos);

 // STOP cancels a START pulse in progress and still completes the D6 pulse.
 levels[7]=HIGH; levels[8]=HIGH; loop(); advance(60);
 send("VAA_HELLO 0123456789abcdef"); advance(150);
 Serial.output.clear();
 send("VAA_CMD 0123456789abcdef 1 START");
 advance(50);
 assert(running && levels[5]==RELAY_ON);
 send("VAA_CMD 0123456789abcdef 2 STOP");
 assert(!running && levels[5]==RELAY_OFF && levels[6]==RELAY_ON);
 advance(150);
 assert(!running && levels[5]==RELAY_OFF && levels[6]==RELAY_OFF);
 assert(Serial.output.find("VAA_ACK 0123456789abcdef 2 STOP")!=std::string::npos);

 std::cout<<"PASS firmware: momentary START, both sorter modes, distinct adjacent pulses, short-gap and watchdog stops\n";
}
