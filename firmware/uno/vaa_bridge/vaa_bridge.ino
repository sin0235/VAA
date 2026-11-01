// Uno R3: D2 đỏ, D3 xanh dương, D4 vàng, D5 Start, D6 Stop. Relay active LOW.
#include <Arduino.h>
#include <string.h>
#include <stdlib.h>

const char VERSION[] = "2.1.0";
const uint8_t PINS[] = {2, 3, 4, 5, 6};
const unsigned long PULSE_MS = 150;
const unsigned long WATCHDOG_MS = 2000;
char input[96], session[17] = "", activeAction[8] = "", lastAction[8] = "";
size_t used = 0;
bool discarding = false, running = false, readyPending = false;
unsigned long activeId = 0, lastId = 0, lastSeen = 0, pulseEnd = 0, heartbeatAt = 0;
int activePin = -1;
const uint8_t SENSOR_PINS[] = {7, 8};
bool sensorState[2], sensorRaw[2];
unsigned long sensorChanged[2], sensorSequence = 0;

void sendSensor(uint8_t i, bool snapshot = false) {
  if (!session[0] || readyPending) return;
  Serial.print(snapshot ? F("VAA_SNAPSHOT ") : F("VAA_SENSOR ")); Serial.print(session); Serial.print(' ');
  Serial.print(++sensorSequence); Serial.print(' '); Serial.print(i+1);
  Serial.print(' '); Serial.println(sensorState[i] ? 1 : 0);
}

void allOff() {
  for (uint8_t i = 0; i < 5; ++i) digitalWrite(PINS[i], HIGH);
  activePin = -1;
}

void reply(const char* kind, unsigned long id, const char* value) {
  Serial.print(kind); Serial.print(' '); Serial.print(session); Serial.print(' ');
  Serial.print(id); Serial.print(' '); Serial.println(value);
}

void ready() {
  Serial.print(F("VAA_READY ")); Serial.print(VERSION); Serial.print(' ');
  Serial.print(session); Serial.println(F(" CONTROL_5_S2"));
  for (uint8_t i=0; i<2; ++i) sendSensor(i, true);
}

void pulse(uint8_t pin, unsigned long id, const char* action) {
  allOff();
  activeId = id;
  strncpy(activeAction, action, sizeof(activeAction)-1);
  activeAction[sizeof(activeAction)-1] = 0;
  activePin = pin;
  digitalWrite(pin, LOW);
  pulseEnd = millis() + PULSE_MS;
}

void stopSystem(unsigned long id, const char* cancelledReason) {
  if (activePin >= 0 && activeId > 0) reply("VAA_ERR", activeId, cancelledReason);
  running = false;
  pulse(6, id, "STOP");
}

bool validNonce(const char* value) {
  if (!value || strlen(value) != 16) return false;
  for (uint8_t i = 0; i < 16; ++i)
    if (!((value[i] >= '0' && value[i] <= '9') || (value[i] >= 'a' && value[i] <= 'f'))) return false;
  return true;
}

bool parseId(const char* value, unsigned long* id) {
  if (!value || !*value) return false;
  unsigned long number = 0;
  for (const char* p = value; *p; ++p) {
    if (*p < '0' || *p > '9' || number > (2147483647UL-(*p-'0'))/10) return false;
    number = number*10 + (*p-'0');
  }
  if (!number) return false;
  *id = number;
  return true;
}

void handle(char* line) {
  char* save;
  char* kind = strtok_r(line, " ", &save);
  char* nonce = strtok_r(NULL, " ", &save);
  if (!kind || !nonce) return;
  if (!strcmp(kind, "VAA_HELLO")) {
    if (!validNonce(nonce) || strtok_r(NULL, " ", &save)) return;
    if (!strcmp(session, nonce)) {
      if (!readyPending) ready();
      return;
    }
    // Phiên mới luôn dừng trước, không kế thừa RUN từ phiên cũ.
    stopSystem(0, "NEW_SESSION");
    strcpy(session, nonce);
    lastId = lastSeen = 0;
    lastAction[0] = 0;
    heartbeatAt = millis();
    readyPending = true;
    return;
  }
  if (!session[0] || strcmp(session, nonce)) return;
  if (!strcmp(kind, "VAA_PING")) {
    if (!strtok_r(NULL, " ", &save)) {
      heartbeatAt = millis();
      for (uint8_t i=0; i<2; ++i) sendSensor(i, true);
    }
    return;
  }
  if (strcmp(kind, "VAA_CMD") || readyPending) return;
  char* idText = strtok_r(NULL, " ", &save);
  char* action = strtok_r(NULL, " ", &save);
  unsigned long id;
  if (!parseId(idText, &id) || !action || strtok_r(NULL, " ", &save)) return;
  if (id == lastId && !strcmp(action, lastAction)) { reply("VAA_ACK", id, action); return; }
  if (activePin >= 0 && id == activeId && !strcmp(action, activeAction)) return;
  if (id <= lastSeen) { reply("VAA_ERR", id, "STALE_ID"); return; }
  int pin = !strcmp(action, "RED") ? 2 : !strcmp(action, "BLUE") ? 3 :
            !strcmp(action, "YELLOW") ? 4 : !strcmp(action, "START") ? 5 :
            !strcmp(action, "STOP") ? 6 : -1;
  if (pin < 0) { reply("VAA_ERR", id, "BAD_ACTION"); return; }
  if (pin == 6) {
    lastSeen = id;
    stopSystem(id, "CANCELLED");
    return;
  }
  if (activePin >= 0) { reply("VAA_ERR", id, "BUSY"); return; }
  if (millis()-heartbeatAt > WATCHDOG_MS) { reply("VAA_ERR", id, "NO_HEARTBEAT"); return; }
  if (pin <= 4 && !running) { reply("VAA_ERR", id, "STOPPED"); return; }
  lastSeen = id;
  if (pin == 5) running = true;
  pulse(pin, id, action);
}

void setup() {
  for (uint8_t i = 0; i < 5; ++i) {
    digitalWrite(PINS[i], HIGH);
    pinMode(PINS[i], OUTPUT);
  }
  for (uint8_t i=0; i<2; ++i) {
    pinMode(SENSOR_PINS[i], INPUT_PULLUP);
    sensorState[i] = sensorRaw[i] = digitalRead(SENSOR_PINS[i]) == LOW;
    sensorChanged[i] = millis();
  }
  Serial.begin(9600);
  Serial.println(F("VAA_BOOT 2.1.0"));
  stopSystem(0, "BOOT");
}

void loop() {
  unsigned long now = millis();
  for (uint8_t i=0; i<2; ++i) {
    bool raw = digitalRead(SENSOR_PINS[i]) == LOW;
    if (raw != sensorRaw[i]) { sensorRaw[i] = raw; sensorChanged[i] = now; }
    if (raw != sensorState[i] && now-sensorChanged[i] >= 20) {
      sensorState[i] = raw;
      sendSensor(i);
    }
  }
  if ((running || (activePin >= 0 && activePin != 6)) && now-heartbeatAt > WATCHDOG_MS) {
    stopSystem(0, "WATCHDOG");
    Serial.print(F("VAA_FAULT ")); Serial.print(session); Serial.println(F(" WATCHDOG"));
    session[0] = 0;
    readyPending = false;
  }
  if (activePin >= 0 && (long)(now-pulseEnd) >= 0) {
    digitalWrite(activePin, HIGH);
    activePin = -1;
    if (activeId > 0) {
      lastId = activeId;
      strcpy(lastAction, activeAction);
      reply("VAA_ACK", activeId, activeAction);
    }
    if (readyPending) { readyPending = false; ready(); }
  }
  while (Serial.available() > 0) {
    const char c = Serial.read();
    if (c == '\n') {
      if (!discarding) { input[used] = 0; handle(input); }
      used = 0; discarding = false;
    } else if (c != '\r' && !discarding) {
      if (used < sizeof(input)-1) input[used++] = c;
      else { used = 0; discarding = true; }
    }
  }
}
