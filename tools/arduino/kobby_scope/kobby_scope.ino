// Timing probe for the pager programming port (same wiring as kobby_bridge).
//
// Send 'g' over USB (115200 baud): the Uno sends STX as 1200 bit/s 7E1, normal
// polarity (idle high), on D11, then records every level change on D10 for
// 300 ms and prints them as "E <microseconds> <level>". 'r' records without
// sending. tools/port_scope.py drives it and decodes the result.

const uint8_t IN_PIN = 10;   // from pager TX
const uint8_t OUT_PIN = 11;  // to pager RX
const unsigned long BIT_US = 833;  // 1200 bit/s
const int MAX_EDGES = 200;

unsigned long t[MAX_EDGES];
uint8_t lv[MAX_EDGES];

void sendFrame(uint8_t byte7) {
  // 7 data bits LSB first, even parity, 1 stop: the same frame as 8N1 with parity in bit 7.
  uint8_t parity = 0;
  for (int i = 0; i < 7; i++) parity ^= (byte7 >> i) & 1;
  uint16_t bits = (byte7 & 0x7F) | (parity << 7);
  noInterrupts();
  unsigned long start = micros();
  digitalWrite(OUT_PIN, LOW);  // start bit
  for (int i = 0; i < 9; i++) {  // 8 bits then stop
    uint8_t level = i < 8 ? (bits >> i) & 1 : 1;
    while (micros() - start < BIT_US * (i + 1)) {}
    digitalWrite(OUT_PIN, level);
  }
  while (micros() - start < BIT_US * 10) {}
  interrupts();
}

void capture() {
  int n = 0;
  uint8_t last = digitalRead(IN_PIN);
  Serial.print("I ");
  Serial.println(last);
  unsigned long start = micros();
  while (micros() - start < 300000UL && n < MAX_EDGES) {
    uint8_t now = digitalRead(IN_PIN);
    if (now != last) {
      t[n] = micros() - start;
      lv[n] = now;
      n++;
      last = now;
    }
  }
  for (int i = 0; i < n; i++) {
    Serial.print("E ");
    Serial.print(t[i]);
    Serial.print(' ');
    Serial.println(lv[i]);
  }
  Serial.println("D");
}

void setup() {
  pinMode(IN_PIN, INPUT);
  pinMode(OUT_PIN, OUTPUT);
  digitalWrite(OUT_PIN, HIGH);  // idle
  Serial.begin(115200);
  Serial.println("kobby_scope ready");
}

void loop() {
  if (!Serial.available()) return;
  char c = Serial.read();
  if (c == 'g') {
    sendFrame(0x02);
    capture();
  } else if (c == 'r') {
    capture();
  }
}
