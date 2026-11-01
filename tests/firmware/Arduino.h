#pragma once
#include <cstdint>
#include <string>
#include <sstream>
#include <deque>
#define HIGH 1
#define LOW 0
#define OUTPUT 1
#define INPUT_PULLUP 2
#define F(x) x
extern unsigned long ticks;
extern int levels[20];
inline unsigned long millis(){return ticks;}
inline void digitalWrite(int pin,int value){levels[pin]=value;}
inline int digitalRead(int pin){return levels[pin];}
inline void pinMode(int,int){}
struct SerialPort {
 std::string output;
 std::deque<char> input;
 void begin(int){}
 int available(){return input.size();}
 char read(){char c=input.front(); input.pop_front(); return c;}
 template<class T> void print(T v){std::ostringstream s;s<<v;output+=s.str();}
 template<class T> void println(T v){print(v);output+="\n";}
};
extern SerialPort Serial;
