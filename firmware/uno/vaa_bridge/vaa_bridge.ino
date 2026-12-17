// Uno R3: 2 trạm độc lập không cần PLC. Active LOW, 115200 baud.
// Camera (đầu băng) -> D7 (Trạm 1: đẩy Đỏ bằng D2) -> D8 (Trạm 2: đẩy Xanh bằng D3) -> Vàng đi thẳng (báo D4).
// D5 phát xung START, D6 phát xung STOP.
#include <Arduino.h>
#include <string.h>
#include <stdlib.h>

const char VERSION[] = "4.3.2";
bool signalsOnly = false;
const uint8_t RED_PIN = 2, BLUE_PIN = 3, YELLOW_PIN = 4, START_PIN = 5, STOP_PIN = 6;
const uint8_t PINS[] = {RED_PIN, BLUE_PIN, YELLOW_PIN, START_PIN, STOP_PIN};
const uint8_t RELAY_ON = LOW, RELAY_OFF = HIGH;

unsigned long sortPulseMs = 350;              // Thời gian kích xi lanh đẩy (D2 Đỏ, D3 Xanh), chỉnh qua VAA_CFG
const unsigned long INDICATOR_PULSE_MS = 150; // Thời gian nháy báo Vàng (D4) và STOP (D6)
const unsigned long START_PULSE_MS = 150;
unsigned long pushDelayMs = 0;                // Độ trễ sau cảm biến (ms), chỉnh qua VAA_CFG
const unsigned long WATCHDOG_MS = 4000;
const unsigned long QUEUE_EXPIRE_MS = 15000;  // Dừng nếu vật quá 15s chưa tới cảm biến
const unsigned long SENSOR_RISE_DEBOUNCE_MS = 25;
const unsigned long SENSOR_FALL_DEBOUNCE_MS = 60;
const unsigned long SIGNAL_OFF_MS = 25;

const uint8_t COLOR_NONE = 0, COLOR_RED = 1, COLOR_BLUE = 2, COLOR_YELLOW = 3;
const uint8_t Q_CAP = 8;

struct Product {
  uint8_t color;
  unsigned long id, stamped;
};
struct Queue {
  Product items[Q_CAP];
  uint8_t head, tail, count;
};
Queue q1 = {}; // Camera -> D7
Queue q2 = {}; // D7 -> D8

void qClear(Queue& q) { q.head = q.tail = q.count = 0; }
bool qPush(Queue& q, Product product, unsigned long now) {
  if (q.count >= Q_CAP) return false;
  product.stamped = now;
  q.items[q.tail] = product;
  q.tail = (q.tail + 1) % Q_CAP;
  q.count++;
  return true;
}
Product qPop(Queue& q) {
  if (!q.count) return {COLOR_NONE, 0, 0};
  Product product = q.items[q.head];
  q.head = (q.head + 1) % Q_CAP;
  q.count--;
  return product;
}
bool qExpired(const Queue& q, unsigned long now) {
  return q.count && now - q.items[q.head].stamped >= QUEUE_EXPIRE_MS;
}

// Quản lý xung độc lập cho từng chân theo thứ tự PINS.
bool pinActive[5] = {false, false, false, false, false};
unsigned long pinStartAt[5] = {0, 0, 0, 0, 0};
unsigned long pinEndAt[5] = {0, 0, 0, 0, 0};
bool pinOutputOn[5] = {false, false, false, false, false};
unsigned long pinProductId[5] = {};
unsigned long colorOffAt[3] = {};

// Trạng thái lệnh blocking (chỉ dùng cho STOP, TEST_R, TEST_B, TEST_Y)
int blockingIdx = -1;
unsigned long blockingId = 0;
char blockingAction[8] = "";

char input[96], session[17] = "", lastAction[8] = "";
size_t used = 0;
bool discarding = false, running = false, readyPending = false;
unsigned long lastId = 0, lastSeen = 0, heartbeatAt = 0;

const uint8_t SENSOR_PINS[] = {7, 8};
bool sensorState[2], sensorRaw[2], sensorShortClear[2];
unsigned long sensorChanged[2], sensorSequence = 0;

int pinToIdx(uint8_t pin) {
  for (uint8_t i = 0; i < 5; ++i) if (PINS[i] == pin) return i;
  return -1;
}

bool sensorsClear() {
  return !sensorState[0] && !sensorState[1]
      && digitalRead(SENSOR_PINS[0]) == HIGH && digitalRead(SENSOR_PINS[1]) == HIGH;
}

void sendSensor(uint8_t i, bool snapshot = false) {
  if (!session[0] || readyPending) return;
  Serial.print(snapshot ? F("VAA_SNAPSHOT ") : F("VAA_SENSOR ")); Serial.print(session); Serial.print(' ');
  Serial.print(++sensorSequence); Serial.print(' '); Serial.print(i+1);
  Serial.print(' '); Serial.println(sensorState[i] ? 1 : 0);
}

void reply(const char* kind, unsigned long id, const char* value) {
  Serial.print(kind); Serial.print(' '); Serial.print(session); Serial.print(' ');
  Serial.print(id); Serial.print(' '); Serial.println(value);
}

void ready() {
  Serial.print(F("VAA_READY ")); Serial.print(VERSION); Serial.print(' ');
  Serial.print(session); Serial.println(F(" DIRECT_5_S2"));
  for (uint8_t i=0; i<2; ++i) sendSensor(i, true);
}

void triggerPin(uint8_t pin, unsigned long durationMs, unsigned long delayMs, unsigned long now) {
  int idx = pinToIdx(pin);
  if (idx < 0) return;
  pinActive[idx] = true;
  pinStartAt[idx] = now + delayMs;
  pinEndAt[idx] = now + delayMs + durationMs;
  if (delayMs == 0) {
    digitalWrite(pin, RELAY_ON);
    pinOutputOn[idx] = true;
  } else {
    digitalWrite(pin, RELAY_OFF);
    pinOutputOn[idx] = false;
  }
}

void cancelAllOutputsExceptStop() {
  for (uint8_t i = 0; i < 4; ++i) {
    digitalWrite(PINS[i], RELAY_OFF);
    pinActive[i] = false;
    pinOutputOn[i] = false;
    pinProductId[i] = 0;
  }
}

void startBlockingPulse(uint8_t pin, unsigned long durationMs, unsigned long id, const char* action, unsigned long now) {
  int idx = pinToIdx(pin);
  blockingIdx = idx;
  blockingId = id;
  strncpy(blockingAction, action, sizeof(blockingAction)-1);
  blockingAction[sizeof(blockingAction)-1] = 0;
  triggerPin(pin, durationMs, 0, now);
}

void stopSystem(unsigned long id, const char* cancelledReason) {
  unsigned long now = millis();
  running = false;
  qClear(q1);
  qClear(q2);
  if (blockingIdx >= 0 && blockingId > 0) reply("VAA_ERR", blockingId, cancelledReason);
  blockingIdx = -1;
  blockingId = 0;
  cancelAllOutputsExceptStop();
  startBlockingPulse(STOP_PIN, INDICATOR_PULSE_MS, id, "STOP", now);
}

void failSystem(const char* reason) {
  stopSystem(0, reason);
  Serial.print(F("VAA_FAULT ")); Serial.print(session); Serial.print(' '); Serial.println(reason);
  session[0] = 0;
  readyPending = false;
}

void stationSensor(uint8_t sensor, unsigned long now) {
  if (!running || !sensorState[sensor]) return;
  const Product product = qPop(sensor == 0 ? q1 : q2);
  if (product.color == COLOR_NONE) {
    failSystem(sensor == 0 ? "UNMATCHED_D7" : "UNMATCHED_D8");
    return;
  }
  if (sensor == 0 && (signalsOnly || product.color != COLOR_RED)) {
    if (!qPush(q2, product, now)) {
      failSystem("QUEUE_FULL_D8");
      return;
    }
    if (product.color != COLOR_RED) return;
  }
  if (sensor == 1 && product.color == COLOR_RED) {
    reply("VAA_PASSED", product.id, "D8");
    return;
  }
  const uint8_t pin = product.color == COLOR_RED ? RED_PIN
                    : product.color == COLOR_BLUE ? BLUE_PIN : YELLOW_PIN;
  reply("VAA_ARRIVED", product.id, sensor == 0 ? "D7" : "D8");
  const int idx = pinToIdx(pin);
  if (pinActive[idx]) {
    failSystem("PULSE_OVERLAP");
    return;
  }
  const bool yellow = pin == YELLOW_PIN;
  unsigned long delayMs = yellow ? 0 : pushDelayMs;
  const unsigned long offMs = now - colorOffAt[idx];
  if (signalsOnly && offMs < SIGNAL_OFF_MS && delayMs < SIGNAL_OFF_MS - offMs) {
    delayMs = SIGNAL_OFF_MS - offMs;
  }
  triggerPin(pin, yellow ? INDICATOR_PULSE_MS : sortPulseMs, delayMs, now);
  pinProductId[idx] = product.id;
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
  unsigned long now = millis();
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
    stopSystem(0, "NEW_SESSION");
    strcpy(session, nonce);
    signalsOnly = false;
    lastId = lastSeen = 0;
    lastAction[0] = 0;
    heartbeatAt = now;
    readyPending = true;
    return;
  }
  if (!session[0] || strcmp(session, nonce)) return;
  if (!strcmp(kind, "VAA_PING")) {
    if (!strtok_r(NULL, " ", &save)) {
      heartbeatAt = now;
      for (uint8_t i=0; i<2; ++i) sendSensor(i, true);
    }
    return;
  }
  if (!strcmp(kind, "VAA_MODE") && !readyPending) {
    const char* mode = strtok_r(NULL, " ", &save);
    if (!running && mode && (!strcmp(mode, "PHYSICAL") || !strcmp(mode, "SIGNALS")) && !strtok_r(NULL, " ", &save)) {
      signalsOnly = !strcmp(mode, "SIGNALS");
      Serial.print(F("VAA_MODE_OK ")); Serial.print(session); Serial.print(' '); Serial.println(mode);
    }
    return;
  }
  if (!strcmp(kind, "VAA_CFG") && !readyPending) {
    char* delayText = strtok_r(NULL, " ", &save);
    char* durText = strtok_r(NULL, " ", &save);
    unsigned long dVal = 0, pVal = 0;
    bool dOk = delayText && *delayText;
    if (dOk) for (const char* p = delayText; *p; ++p) { if (*p < '0' || *p > '9') { dOk = false; break; } dVal = dVal * 10 + (*p - '0'); if (dVal > 3000) { dOk = false; break; } }
    bool pOk = durText && *durText;
    if (pOk) for (const char* p = durText; *p; ++p) { if (*p < '0' || *p > '9') { pOk = false; break; } pVal = pVal * 10 + (*p - '0'); if (pVal > 2000) { pOk = false; break; } }
    if (dOk && pOk && pVal >= 50 && !strtok_r(NULL, " ", &save)) {
      pushDelayMs = dVal;
      sortPulseMs = pVal;
      Serial.print(F("VAA_CFG_OK ")); Serial.print(session); Serial.print(' ');
      Serial.print(pushDelayMs); Serial.print(' '); Serial.println(sortPulseMs);
    }
    return;
  }
  if (strcmp(kind, "VAA_CMD") || readyPending) return;
  char* idText = strtok_r(NULL, " ", &save);
  char* action = strtok_r(NULL, " ", &save);
  unsigned long id;
  if (!parseId(idText, &id) || !action || strtok_r(NULL, " ", &save)) return;
  if (id == lastId && !strcmp(action, lastAction)) { reply("VAA_ACK", id, action); return; }
  if (blockingIdx >= 0 && id == blockingId && !strcmp(action, blockingAction)) return;
  if (id <= lastSeen) { reply("VAA_ERR", id, "STALE_ID"); return; }

  const bool testRed = !strcmp(action, "TEST_R");
  const bool testBlue = !strcmp(action, "TEST_B");
  const bool testYellow = !strcmp(action, "TEST_Y");
  const bool isRed = !strcmp(action, "RED");
  const bool isBlue = !strcmp(action, "BLUE");
  const bool isYellow = !strcmp(action, "YELLOW");
  const bool isStart = !strcmp(action, "START");
  const bool isStop = !strcmp(action, "STOP");

  if (!(testRed || testBlue || testYellow || isRed || isBlue || isYellow || isStart || isStop)) {
    reply("VAA_ERR", id, "BAD_ACTION");
    return;
  }
  if (isStop) {
    lastSeen = id;
    stopSystem(id, "CANCELLED");
    return;
  }
  if (blockingIdx >= 0) { reply("VAA_ERR", id, "BUSY"); return; }
  if (now - heartbeatAt > WATCHDOG_MS) { reply("VAA_ERR", id, "NO_HEARTBEAT"); return; }

  if (testRed || testBlue || testYellow) {
    if (running || !sensorsClear()) {
      reply("VAA_ERR", id, running ? "RUNNING" : "NOT_CLEAR");
      return;
    }
    lastSeen = id;
    uint8_t pin = testRed ? RED_PIN : testBlue ? BLUE_PIN : YELLOW_PIN;
    unsigned long ms = testYellow ? INDICATOR_PULSE_MS : sortPulseMs;
    startBlockingPulse(pin, ms, id, action, now);
    return;
  }
  if (isStart) {
    if (running || !sensorsClear()) {
      reply("VAA_ERR", id, "NOT_CLEAR");
      return;
    }
    lastId = lastSeen = id;
    strcpy(lastAction, action);
    qClear(q1);
    qClear(q2);
    running = true;
    triggerPin(START_PIN, START_PULSE_MS, 0, now);
    reply("VAA_ACK", id, action);
    return;
  }
  // Lệnh màu từ Camera: xếp ngay vào hàng đợi Trạm 1 và ACK ngay để Camera nhận vật tiếp theo liên tục
  if (!running) {
    reply("VAA_ERR", id, "STOPPED");
    return;
  }
  uint8_t color = isRed ? COLOR_RED : isBlue ? COLOR_BLUE : COLOR_YELLOW;
  if (!qPush(q1, {color, id, 0}, now)) {
    failSystem("QUEUE_FULL_D7");
    return;
  }
  lastId = lastSeen = id;
  strcpy(lastAction, action);
  reply("VAA_ACK", id, action);
}

void setup() {
  for (uint8_t i = 0; i < 5; ++i) {
    digitalWrite(PINS[i], RELAY_OFF);
    pinMode(PINS[i], OUTPUT);
  }
  for (uint8_t i=0; i<3; ++i) colorOffAt[i] = millis() - SIGNAL_OFF_MS;
  for (uint8_t i=0; i<2; ++i) {
    pinMode(SENSOR_PINS[i], INPUT_PULLUP);
    sensorState[i] = sensorRaw[i] = digitalRead(SENSOR_PINS[i]) == LOW;
    sensorChanged[i] = millis();
  }
  Serial.begin(115200);
  Serial.print(F("VAA_BOOT ")); Serial.println(VERSION);
  stopSystem(0, "BOOT");
}

void loop() {
  unsigned long now = millis();
  if (running && now - heartbeatAt > WATCHDOG_MS) failSystem("WATCHDOG");
  if (running && (qExpired(q1, now) || qExpired(q2, now))) failSystem("QUEUE_EXPIRED");
  for (uint8_t i=0; i<2; ++i) {
    const bool raw = digitalRead(SENSOR_PINS[i]) == LOW;
    if (raw != sensorRaw[i]) {
      const unsigned long clearMs = now - sensorChanged[i];
      sensorShortClear[i] = false;
      if (running && signalsOnly && raw && sensorState[i]) {
        if (clearMs >= SENSOR_FALL_DEBOUNCE_MS) {
          sensorState[i] = false;
          sendSensor(i);
        } else {
          sensorShortClear[i] = clearMs >= SENSOR_RISE_DEBOUNCE_MS;
        }
      }
      sensorRaw[i] = raw;
      sensorChanged[i] = now;
    }
    if (running && sensorShortClear[i] && now - sensorChanged[i] >= SENSOR_RISE_DEBOUNCE_MS) {
      failSystem(i == 0 ? "SHORT_GAP_D7" : "SHORT_GAP_D8");
    }
  }
  // Hủy xung test tại chỗ nếu cảm biến có vật
  if (!running && blockingIdx >= 0 && blockingIdx <= 2 && !sensorsClear()) {
    stopSystem(0, "NOT_CLEAR");
  }
  // Cập nhật các chân xung độc lập
  for (uint8_t i = 0; i < 5; ++i) {
    if (!pinActive[i]) continue;
    if (!pinOutputOn[i] && (long)(now - pinStartAt[i]) >= 0) {
      if ((long)(now - pinEndAt[i]) >= 0) {
        failSystem("PULSE_MISSED");
        break;
      }
      digitalWrite(PINS[i], RELAY_ON);
      pinOutputOn[i] = true;
    }
    if ((long)(now - pinEndAt[i]) >= 0) {
      digitalWrite(PINS[i], RELAY_OFF);
      pinActive[i] = false;
      pinOutputOn[i] = false;
      if (i < 3) colorOffAt[i] = now;
      if (pinProductId[i]) {
        reply("VAA_PULSED", pinProductId[i], PINS[i] == RED_PIN ? "D2" : PINS[i] == BLUE_PIN ? "D3" : "D4");
        pinProductId[i] = 0;
      }
      if (blockingIdx == (int)i) {
        if (blockingId > 0) {
          lastId = blockingId;
          strcpy(lastAction, blockingAction);
          reply("VAA_ACK", blockingId, blockingAction);
        }
        blockingIdx = -1;
        blockingId = 0;
        if (readyPending) { readyPending = false; ready(); }
      }
    }
  }
  // Hoàn tất xung cũ trước khi cạnh mới có thể đặt lịch cùng chân.
  for (int8_t i=1; i>=0; --i) {
    const bool raw = sensorRaw[i];
    const unsigned long required = raw ? SENSOR_RISE_DEBOUNCE_MS : SENSOR_FALL_DEBOUNCE_MS;
    if (raw != sensorState[i] && now - sensorChanged[i] >= required) {
      sensorState[i] = raw;
      sendSensor(i);
      stationSensor(i, now);
    }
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
